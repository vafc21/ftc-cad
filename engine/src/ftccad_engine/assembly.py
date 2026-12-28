"""STEP, IGES and BREP files read as an assembly (XCAF): names, colours, and repeated parts kept once with their
placements. Mesh files are read in meshes.py."""
from __future__ import annotations

import errno
import json
import math
import os
import re
import shutil
import struct
from array import array
from collections.abc import Callable, Iterable, Iterator

from build123d import Vector
from OCP.BinTools import BinTools
from OCP.BinXCAFDrivers import BinXCAFDrivers, BinXCAFDrivers_DocumentRetrievalDriver
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform
from OCP.BRepLib import BRepLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.collections import (
    IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString,
    Sequence_TCollection_AsciiString,
    Sequence_TDF_Label,
)
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESCAFControl import IGESCAFControl_Reader
from OCP.Interface import Interface_Static
from OCP.Message import Message_ProgressRange
from OCP.PCDM import PCDM_ReaderStatus, PCDM_StoreStatus
from OCP.RWGltf import RWGltf_CafWriter
from OCP.RWMesh import RWMesh_CoordinateSystem
from OCP.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

from .kinds import MM_PER_UNIT, NAMES
from .measure import _vec

COPY_FILES: tuple[str, ...] = ("assembly.xbf",)
"""The files of the assembly copy, inside the folder given to save_copy and open_copy.

One XBF (OCCT's binary XCAF document). Chosen by the Task 1 spike on 2026-12-20: a three-part fixture
saved with XCAFApp_Application.SaveAs came back in a new process through
BinXCAFDrivers_DocumentRetrievalDriver.Read (PCDM_RS_OK, 1-2 ms) with its names, the red colour, and both
wheel components pointing at one shape label; no face triangulated; a STEP written from it has 3 assembly
occurrences and 2 solid bodies. The real robot's XBF (194 MB) saves in about 1 s and reopens in 2.6 s.
(XCAFApp_Application.Open hands back an empty document from Python, so it is not used.)
"""

LINEAR_DEFLECTION = 0.3  # mm, for the 3D model
ANGULAR_DEFLECTION = 0.5  # radians

_FORMAT = "BinXCAF"
_UNIT_NAMES = {"MILLIMETRE": "mm", "INCH": "in", "METRE": "m"}
_SAVE_FAILED = "The file could not be saved."
NO_SPACE = "There isn't enough space on this laptop for this file."
SPACE_ERRORS = frozenset({errno.ENOSPC, errno.EDQUOT})  # a full disk, or the user's share of it used up
# OCCT says only that a write failed. With less than this left on the disk afterwards, the disk is the likely
# cause: the convert's writes are 100-200 MB each for a big robot.
_LOW_SPACE = 200 * 1024 * 1024
# For write_step, put back afterwards. No display triangles; and no curve of each edge on each of its faces
# (PCURVE): the original robot file has none and readers make them again, and with them its STEP was 767 MB,
# 4.2 times the original (without them 333 MB, 1.8 times, as OCCT writes a point once per use: see
# merge_repeated_values).
_STEP_SETTINGS = {"write.step.tessellated": "Off", "write.surfacecurve.mode": "Off", "write.step.unit": "MM"}
# Names some CAD exports give every body (Onshape via HOOPS writes "0"); the instance then has the real name.
_GENERIC_NAMES = {"", "COMPOUND", "SOLID", "SHELL"}
# A point or direction as OCCT writes it: "#12 = CARTESIAN_POINT('',(0.,0.,1.));", maybe over several lines.
_REPEATED_VALUE = re.compile(
    rb"\s*#(\d+)\s*=\s*(CARTESIAN_POINT|DIRECTION)\s*\(\s*''\s*,\s*(\([^()']*\))\s*\)\s*;\s*"
)
_ENTITY_ID = re.compile(rb"\s*#(\d+)\s*=")
_TEXT_OR_REFERENCE = re.compile(rb"'(?:[^']|'')*'|#(\d+)")  # a reference inside text is part of the text
_SPACE = re.compile(rb"\s+")
_OCCURRENCE = re.compile(r"\s+(<[0-9]+>|\([0-9]+\))$")  # "Roller Shim <3>", "Roller Shim (3)"; not "Standoff(8)"


class ImportProblem(Exception):
    """A CAD file that can't be used, or a copy that can't be written; kind and message go to the app."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def damaged(what: str) -> ImportProblem:
    """what: "STL file", "zip"."""
    return ImportProblem("damaged", f"This {what} can't be read. It may be damaged or only half copied.")


def is_out_of_space(error: OSError) -> bool:
    return error.errno in SPACE_ERRORS


def _write_failed(path: str, error: OSError | None = None) -> ImportProblem:
    """Why writing path failed, for the user: no space left, or a plain failure."""
    if error is not None:
        full = is_out_of_space(error)
    else:
        try:
            full = shutil.disk_usage(os.path.dirname(os.path.abspath(path))).free < _LOW_SPACE
        except OSError:
            full = False
    return ImportProblem("space", NO_SPACE) if full else ImportProblem("export", _SAVE_FAILED)


_app_ready = False


def _app() -> XCAFApp_Application:
    global _app_ready
    app = XCAFApp_Application.GetApplication_s()
    if not _app_ready:
        BinXCAFDrivers.DefineFormat_s(app)
        _app_ready = True
    return app


def _labels(sequence: Sequence_TDF_Label) -> list[TDF_Label]:
    return [sequence.Value(i) for i in range(1, sequence.Length() + 1)]


def set_name(label: TDF_Label, text: str) -> None:
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(text))


def _free_labels(doc: TDocStd_Document) -> list[TDF_Label]:
    """The top shapes of the document: the shapes that are not a component of another."""
    labels = Sequence_TDF_Label()
    XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()).GetFreeShapes(labels)
    return _labels(labels)


def _free_shapes(doc: TDocStd_Document) -> list:
    return [XCAFDoc_ShapeTool.GetShape_s(label) for label in _free_labels(doc)]


def _units(reader: STEPCAFControl_Reader) -> str:
    lengths, angles, solid_angles = (Sequence_TCollection_AsciiString() for _ in range(3))
    reader.Reader().FileUnits(lengths, angles, solid_angles)
    names: list[str] = []
    for i in range(1, lengths.Length() + 1):
        raw = lengths.Value(i).ToCString()
        name = _UNIT_NAMES.get(raw.upper(), raw.lower())
        if name not in names:
            names.append(name)
    return ", ".join(names)


def new_document() -> TDocStd_Document:
    """An empty XCAF document of the copy's format."""
    doc = TDocStd_Document(TCollection_ExtendedString(_FORMAT))
    _app().InitDocument(doc)
    return doc


def read_step(path: str) -> tuple[TDocStd_Document, str]:
    """The file as an XCAF document (geometry in mm) and the length units it declares ("mm", "in", ...)."""
    doc = new_document()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(False)
    try:
        # OCCT throws on some broken files rather than saying it failed.
        is_read = reader.ReadFile(path) == IFSelect_RetDone and reader.Transfer(doc)
    except Exception:
        is_read = False
    if not is_read:
        raise damaged("STEP file")
    if not _has_solid(doc):
        raise ImportProblem("no_solids", "This STEP file has no solid parts.")
    return doc, _units(reader)


def _has_solid(doc: TDocStd_Document) -> bool:
    return any(TopExp_Explorer(shape, TopAbs_SOLID).More() for shape in _free_shapes(doc))


def read_solids(kind: str, path: str, unit: str | None) -> tuple[TDocStd_Document, str, str]:
    """A STEP, IGES or BREP file as read_step gives it, with where its units are from: "file", or "assumed" and
    "picked" (unit) for BREP, which has none."""
    if kind == "step":
        return *read_step(path), "file"
    if kind == "iges":
        return *_read_iges(path), "file"
    return _read_brep(path, unit or "mm"), unit or "mm", "picked" if unit else "assumed"


def _only_surfaces(name: str) -> ImportProblem:
    return ImportProblem("no_solids", f"This {name} file has surfaces but no solid parts. Save it as STEP in the "
                                      "program it comes from, then drop that here.")


# As IGES numbers them. OCCT turns all of them into mm.
_IGES_UNITS = {1: "in", 2: "mm", 4: "ft", 6: "m", 10: "cm"}
# mm: how far apart the edges of two IGES surfaces may lie and still be one edge. The wider one only if gaps are left.
_SEWING = (0.01, 0.1)


def _read_iges(path: str) -> tuple[TDocStd_Document, str]:
    doc = new_document()
    reader = IGESCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(False)
    try:
        is_read = reader.ReadFile(path) == IFSelect_RetDone and reader.Transfer(doc)
    except Exception:
        is_read = False
    if not is_read or not _free_labels(doc):
        raise damaged("IGES file")
    units = _IGES_UNITS.get(reader.IGESModel().GlobalSection().UnitFlag(), "mm")
    if not _has_solid(doc):
        doc = _sewn(_free_shapes(doc))
    if not _has_solid(doc):
        raise _only_surfaces("IGES")
    return doc, units


def _sewn(shapes: list) -> TDocStd_Document:
    """Solids of loose surfaces: most programs write IGES that way. What doesn't close stays a surface, so that
    nothing of the file is missing."""
    for tolerance in _SEWING:
        sewing = BRepBuilderAPI_Sewing(tolerance)
        for shape in shapes:
            sewing.Add(shape)
        sewing.Perform()
        if sewing.NbFreeEdges() == 0:
            break
    doc = new_document()
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    sewn = sewing.SewedShape()
    if sewn.IsNull():
        return doc
    shells = TopExp_Explorer(sewn, TopAbs_SHELL)
    while shells.More():
        shell = TopoDS.Shell(shells.Current())
        if BRep_Tool.IsClosed_s(shell):
            solid = BRepBuilderAPI_MakeSolid(shell).Solid()
            BRepLib.OrientClosedSolid_s(solid)
            set_name(tool.AddShape(solid, False), "Part")
        else:
            set_name(tool.AddShape(shell, False), "Surface")
        shells.Next()
    faces = TopExp_Explorer(sewn, TopAbs_FACE, TopAbs_SHELL)  # those in no shell
    while faces.More():
        set_name(tool.AddShape(faces.Current(), False), "Surface")
        faces.Next()
    return doc


# The last shape's "*", then the whole's number and place. OCCT looks for them forever in a text file cut before them.
_BREP_END = re.compile(rb"\*\s+[+-]?\d+ \d+\s*$")


def _read_brep(path: str, unit: str) -> TDocStd_Document:
    shape = TopoDS_Shape()
    with open(path, "rb") as file:
        is_binary = b"Open CASCADE Topology" in file.read(100)
        file.seek(-min(100, os.path.getsize(path)), os.SEEK_END)
        is_whole = is_binary or _BREP_END.search(file.read())
    try:
        is_read = is_whole and (BinTools.Read_s(shape, path) if is_binary else BRepTools.Read_s(shape, path, BRep_Builder()))
    except Exception:
        is_read = False
    if not is_read or shape.IsNull():
        raise damaged(f"{NAMES['brep']} file")
    if MM_PER_UNIT[unit] != 1:
        scale = gp_Trsf()
        scale.SetScaleFactor(MM_PER_UNIT[unit])
        shape = BRepBuilderAPI_Transform(shape, scale, True).Shape()
    doc = new_document()
    set_name(XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()).AddShape(shape, False), "Part")
    if not _has_solid(doc):
        raise _only_surfaces(NAMES["brep"])
    return doc


def save_copy(doc: TDocStd_Document, folder: str) -> None:
    """Save the assembly copy into folder. Call before meshing, so that no triangles are saved."""
    path = os.path.join(folder, COPY_FILES[0])
    if _app().SaveAs(doc, TCollection_ExtendedString(path, True)) != PCDM_StoreStatus.PCDM_SS_OK:
        raise _write_failed(path)


def open_copy(folder: str) -> TDocStd_Document:
    """The assembly saved by save_copy into folder."""
    doc = TDocStd_Document(TCollection_ExtendedString(_FORMAT))
    driver = BinXCAFDrivers_DocumentRetrievalDriver()
    driver.Read(TCollection_ExtendedString(os.path.join(folder, COPY_FILES[0]), True), doc, _app())
    if driver.GetStatus() != PCDM_ReaderStatus.PCDM_RS_OK:
        raise RuntimeError(f"The assembly copy in {folder!r} did not open: {driver.GetStatus()}")
    return doc


def placement(at, turn) -> TopLoc_Location:
    """Turn about the fixed X axis by turn[0] degrees, then Y by turn[1], then Z by turn[2], then move by at (mm).

    So a point p goes to at + Rz * Ry * Rx * p (protocol/fixtures/robot/turns.json).
    """
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*at))
    for axis, degrees in zip(((0, 0, 1), (0, 1, 0), (1, 0, 0)), reversed(turn)):
        rotation = gp_Trsf()
        rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(*axis)), math.radians(degrees))
        trsf.Multiply(rotation)  # trsf = trsf * rotation: the rotation applies first
    return TopLoc_Location(trsf)


def write_step(doc: TDocStd_Document, path: str) -> None:
    """The document as a STEP file in mm with its names and colours, and no display triangles."""
    STEPCAFControl_Controller.Init_s()  # defines the settings; "write.step.tessellated" only exists after it
    writer = STEPCAFControl_Writer()
    before = {name: Interface_Static.CVal_s(name) for name in _STEP_SETTINGS}
    try:
        for name, value in _STEP_SETTINGS.items():
            if not Interface_Static.SetCVal_s(name, value):
                raise RuntimeError(f"The STEP setting {name!r} could not be set to {value!r}.")
        writer.SetNameMode(True)
        writer.SetColorMode(True)
        if not writer.Transfer(doc, STEPControl_AsIs) or writer.Write(path) != IFSelect_RetDone:
            raise _write_failed(path)
    finally:
        for name, value in before.items():
            Interface_Static.SetCVal_s(name, value)
    merge_repeated_values(path)


def merge_repeated_values(path: str) -> None:
    """Keep one entity per point or direction value in the STEP file at path, and point every use at it.

    OCCT writes a CARTESIAN_POINT or DIRECTION for every use; the real robot's STEP had 2.72 million points
    of which 1.12 million differ. Only unnamed ones whose text is the same (spaces aside) are merged, so no
    shape changes. Reads the file twice and never holds all of it: the first pass maps each repeated
    entity's number to the first one with its value, the second writes the file again without them.
    """
    values: dict[bytes, int] = {}
    kept = array("I")  # kept[n]: the entity that replaces entity n, 0 if n stays
    with open(path, "rb") as file:
        for entity in _data_entities(file, lambda _line: None):
            match = _REPEATED_VALUE.fullmatch(entity)
            if match:
                number = int(match[1])
                first = values.setdefault(match[2] + _SPACE.sub(b"", match[3]), number)
                if first != number:
                    if number >= len(kept):
                        kept.frombytes(bytes(kept.itemsize * (number + 1 - len(kept))))
                    kept[number] = first
    del values
    if not any(kept):
        return

    def kept_reference(match: re.Match) -> bytes:
        number = match[1] and int(match[1])
        return b"#%d" % kept[number] if number and number < len(kept) and kept[number] else match[0]

    merged = path + ".merging"
    try:
        with open(path, "rb") as file, open(merged, "wb") as out:
            for entity in _data_entities(file, out.write):
                number = _ENTITY_ID.match(entity)
                if int(number[1]) < len(kept) and kept[int(number[1])]:
                    continue
                out.write(entity[:number.end()] + _TEXT_OR_REFERENCE.sub(kept_reference, entity[number.end():]))
        os.replace(merged, path)
    except BaseException as error:
        try:
            os.remove(merged)
        except OSError:
            pass
        if isinstance(error, OSError):
            raise _write_failed(path, error) from None
        raise


def _data_entities(lines: Iterable[bytes], other: Callable[[bytes], None]) -> Iterator[bytes]:
    """Each entity of the DATA section of a STEP file's lines, with its line breaks; every other line to other.

    An entity starts on a new line and ends with the first line that ends in ";" outside text, as OCCT writes.
    """
    section, entity, quotes = "header", [], 0
    for line in lines:
        bare = line.strip()
        if section != "data" or (not entity and bare in (b"", b"ENDSEC;")):
            other(line)
            if section == "header" and bare == b"DATA;":
                section = "data"
            elif section == "data" and bare == b"ENDSEC;":
                section = "end"
            continue
        entity.append(line)
        quotes += line.count(b"'")  # an escaped quote ('') counts twice, so the parity says inside or not
        if quotes % 2 == 0 and bare.endswith(b";"):
            yield b"".join(entity)
            entity, quotes = [], 0
    if section != "end" or entity:
        raise RuntimeError("The STEP file ends inside its DATA section.")


def write_glb(doc: TDocStd_Document, path: str) -> None:
    """The 3D model: metres, Y up (glTF's own), each repeated part one mesh used by several nodes."""
    for shape in _free_shapes(doc):
        BRepMesh_IncrementalMesh(shape, LINEAR_DEFLECTION, False, ANGULAR_DEFLECTION, True)
    writer = RWGltf_CafWriter(TCollection_AsciiString(path), True)
    # As build123d's export_gltf: the shapes are in mm with Z up, glTF wants metres with Y up.
    converter = writer.ChangeCoordinateSystemConverter()
    converter.SetInputLengthUnit(0.001)
    converter.SetInputCoordinateSystem(RWMesh_CoordinateSystem.RWMesh_CoordinateSystem_Zup)
    writer.SetParallel(True)
    written = writer.Perform(
        doc, IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString(), Message_ProgressRange()
    )
    if not written:
        raise _write_failed(path)
    try:
        _share_repeated_meshes(path)
    except OSError as error:
        raise _write_failed(path, error) from None


def _share_repeated_meshes(path: str) -> None:
    """Make every use of a repeated part point at one mesh.

    The writer shares the triangles of a repeated part, but gives each use its own copy of the mesh
    entry; the app reads each mesh entry once (app/src/view/glb.ts), so equal entries become one.
    """
    with open(path, "rb") as file:
        data = memoryview(file.read())
    json_length = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(bytes(data[20:20 + json_length]))
    meshes, index_of, kept, new_index = gltf.get("meshes", []), {}, [], []
    for mesh in meshes:
        key = json.dumps(mesh, sort_keys=True)
        if key not in index_of:
            index_of[key] = len(kept)
            kept.append(mesh)
        new_index.append(index_of[key])
    if len(kept) == len(meshes):
        return
    gltf["meshes"] = kept
    for node in gltf.get("nodes", []):
        if "mesh" in node:
            node["mesh"] = new_index[node["mesh"]]
    text = json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)  # chunks keep a length that is a multiple of 4
    rest = data[20 + json_length:]
    with open(path, "wb") as file:
        file.write(struct.pack("<4sII", b"glTF", 2, 20 + len(text) + len(rest)))
        file.write(struct.pack("<I4s", len(text), b"JSON"))
        file.write(text)
        file.write(rest)


def _add_exact(box: Bnd_Box, shape) -> None:
    BRepBndLib.AddOptimal_s(shape, box, False, False)  # the geometry, not the mesh


def _size(box: Bnd_Box) -> list[float]:
    if box.IsVoid():
        return [0.0, 0.0, 0.0]
    low, high = box.CornerMin(), box.CornerMax()
    return _vec(Vector(high.X() - low.X(), high.Y() - low.Y(), high.Z() - low.Z()))


def _meshed_size(shape) -> list[float]:
    """From the model's triangles, so call after write_glb: fast, and up to the deflection too large."""
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, True)
    return _size(box)


def _label_name(label: TDF_Label | None) -> str:
    """The label's name; "" when it has none, or only the "=>[0:1:1:2]" that XCAF makes up for an instance."""
    # Asked first: in this binding FindAttribute crashes the process for an attribute that isn't there.
    if label is None or not label.IsAttribute(TDataStd_Name.GetID_s()):
        return ""
    name = TDataStd_Name()
    label.FindAttribute(TDataStd_Name.GetID_s(), name)
    text = name.Get().ToExtString()
    return "" if text.startswith("=>[") else text


def _is_generic(name: str) -> bool:
    return name.strip().upper() in _GENERIC_NAMES or name.strip().isdecimal()


def _part_name(shape: TDF_Label, instance_name: str) -> str:
    """The shape's own name; if that is generic, instance_name without " <3>" or " (3)" (if it has one)."""
    own = _label_name(shape)
    if _is_generic(own):
        from_instance = _OCCURRENCE.sub("", instance_name).strip()
        if from_instance:
            return from_instance
    return own or "Unnamed part"


def _count_parts(label: TDF_Label, counts: dict[str, list], instance: TDF_Label | None = None) -> None:
    """Add each simple shape met in label's expanded tree to counts.

    counts: entry -> [label, name of its first instance that has a real one ("" if none has), times used].
    """
    if XCAFDoc_ShapeTool.IsReference_s(label):
        referred = TDF_Label()
        XCAFDoc_ShapeTool.GetReferredShape_s(label, referred)
        _count_parts(referred, counts, label)
    elif XCAFDoc_ShapeTool.IsAssembly_s(label):
        components = Sequence_TDF_Label()
        XCAFDoc_ShapeTool.GetComponents_s(label, components, False)
        for component in _labels(components):
            _count_parts(component, counts)
    else:
        entry = TCollection_AsciiString()
        TDF_Tool.Entry_s(label, entry)
        found = counts.setdefault(entry.ToCString(), [label, "", 0])
        if not found[1]:
            # An instance written without a name reads back as "=>[0:1:1:2]" (dropped by _label_name) or as
            # a number the reader makes up: neither is a name.
            name = _label_name(instance)
            found[1] = "" if _is_generic(name) else name
        found[2] += 1


def report(doc: TDocStd_Document, units: str) -> dict:
    """Units, total size, number of solids (every repeat counted) and the parts list, sorted by name then size.

    Call after write_glb: part sizes come from its triangles (within LINEAR_DEFLECTION; exact boxes of the
    real robot's parts took 27 s). The total size stays exact (53 s on the real robot).
    """
    total, solids, counts = Bnd_Box(), 0, {}
    for label in _free_labels(doc):
        shape = XCAFDoc_ShapeTool.GetShape_s(label)
        _add_exact(total, shape)
        explorer = TopExp_Explorer(shape, TopAbs_SOLID)
        while explorer.More():
            solids += 1
            explorer.Next()
        _count_parts(label, counts)
    parts = [
        {
            "name": _part_name(label, instance_name),
            "size": _meshed_size(XCAFDoc_ShapeTool.GetShape_s(label)),
            "count": count,
        }
        for label, instance_name, count in counts.values()
    ]
    return {
        "units": units,
        "total_size": _size(total),
        "solids": solids,
        "parts": sorted(parts, key=lambda part: (part["name"], part["size"])),
    }
