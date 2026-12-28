"""The export_robot request: one STEP of the items of a robot, each at its place."""
from __future__ import annotations

from collections.abc import Callable

from OCP.collections import Sequence_TDF_Label
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_Editor, XCAFDoc_ShapeTool

from . import assembly

NOTHING_TO_EXPORT = "There is nothing to export."


def export_robot(name: str, items: list[dict], path: str, stage: Callable[[str], None]) -> None:
    """Write the STEP file at path: an assembly called name with one sub-assembly per item, at its place.

    A "file" item is an assembly copy (its folder in "copy"), a "subsystem" item a STEP file ("step");
    each has "name", "at" (mm) and "turn" (degrees, as assembly.placement). The file items come first.
    stage(name) is called as each stage starts: "open" (only if there is a file item), "place", "write".
    Nothing is meshed. Raises assembly.ImportProblem.
    """
    if not items:
        raise assembly.ImportProblem("export", NOTHING_TO_EXPORT)
    doc = assembly.new_document()
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # mm
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    robot = shapes.NewShape()
    assembly.set_name(robot, name)
    files = [item for item in items if item["kind"] == "file"]
    if files:
        stage("open")
    for item in files:
        _add(shapes, robot, item, assembly.open_copy(item["copy"]))
    stage("place")
    for item in items:
        if item["kind"] == "subsystem":
            _add(shapes, robot, item, assembly.read_step(item["step"])[0])
    shapes.UpdateAssemblies()
    stage("write")
    assembly.write_step(doc, path)


def _add(shapes: XCAFDoc_ShapeTool, robot: TDF_Label, item: dict, source: TDocStd_Document) -> None:
    """Put every top shape of source into a new assembly named after the item, placed in robot.

    The copy of a mesh that can't be a body holds no shape. The app leaves such an item out and says so before the
    export; if one comes here anyway, the export stops rather than write a file that silently lacks it.

    Extract copies each shape's tree with its names and colours, and a body used several times stays
    one body. The shapes themselves are shared with source, not copied.
    """
    tops = Sequence_TDF_Label()
    XCAFDoc_DocumentTool.ShapeTool_s(source.Main()).GetFreeShapes(tops)
    if tops.Length() == 0:
        raise assembly.ImportProblem("export", f'The mesh "{item["name"]}" can\'t go into a STEP file.')
    wrapper = shapes.NewShape()
    assembly.set_name(wrapper, item["name"])
    if not XCAFDoc_Editor.Extract_s(tops, wrapper):
        raise RuntimeError(f"The shapes of {item['name']!r} could not be copied.")
    shapes.AddComponent(robot, wrapper, assembly.placement(item["at"], item["turn"]))
