"""Small STEP assemblies for the convert tests, built with XCAF as CAD programs write them."""
from contextlib import contextmanager

from build123d import Box, Cylinder, Face
from OCP.gp import gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Message import Message
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

WHEEL_AT = [(40, 0, 15), (-40, 0, 15)]


def _new_doc():
    doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    XCAFApp_Application.GetApplication_s().InitDocument(doc)
    return doc, XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())


def _name(label, text: str) -> None:
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(text))


def _at(x: float, y: float, z: float) -> TopLoc_Location:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(x, y, z))
    return TopLoc_Location(trsf)


@contextmanager
def quiet_occt():
    """Keep OCCT's messages (progress lines, parse errors) out of the test output while inside."""
    messenger = Message.DefaultMessenger_s()
    printers = list(messenger.Printers())
    for printer in printers:
        messenger.RemovePrinter(printer)
    try:
        yield
    finally:
        for printer in printers:
            messenger.AddPrinter(printer)


def _write(doc, path, unit: str = "MM") -> None:
    writer = STEPCAFControl_Writer()  # first: it defines the "write.step.unit" setting
    assert Interface_Static.SetCVal_s("write.step.unit", unit)
    try:
        with quiet_occt():
            writer.SetNameMode(True)
            writer.SetColorMode(True)
            assert writer.Transfer(doc, STEPControl_AsIs)
            assert writer.Write(str(path)) == IFSelect_RetDone
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")


def write_three_part_step(path) -> None:
    """"Test robot": a red "Base plate" once and one "Wheel" body used twice."""
    doc, shapes = _new_doc()
    root = shapes.NewShape()
    _name(root, "Test robot")
    plate = shapes.AddShape(Box(100, 60, 5).wrapped, False)
    _name(plate, "Base plate")
    red = Quantity_Color(1, 0, 0, Quantity_TOC_RGB)
    XCAFDoc_DocumentTool.ColorTool_s(doc.Main()).SetColor(plate, red, XCAFDoc_ColorSurf)
    wheel = shapes.AddShape(Cylinder(20, 10).wrapped, False)
    _name(wheel, "Wheel")
    shapes.AddComponent(root, plate, TopLoc_Location())
    for at in WHEEL_AT:
        shapes.AddComponent(root, wheel, _at(*at))
    shapes.UpdateAssemblies()
    _write(doc, path)


def write_generic_names(path, shape_name="COMPOUND", instance_names=("Roller Shim <1>", "Roller Shim <2>")) -> None:
    """"Rollers": one body named shape_name (generic, as some CAD exports write), used once per instance name.

    An instance name of None leaves that instance unnamed.
    """
    doc, shapes = _new_doc()
    root = shapes.NewShape()
    _name(root, "Rollers")
    roller = shapes.AddShape(Box(10, 10, 4).wrapped, False)
    # OCCT writes a name of its own for an unnamed product, so an empty name is put in afterwards.
    _name(roller, shape_name or "NO NAME")
    for i, instance_name in enumerate(instance_names):
        instance = shapes.AddComponent(root, roller, _at(20 * i, 0, 0))
        if instance_name is not None:  # None: an instance without a name
            _name(instance, instance_name)
    shapes.UpdateAssemblies()
    _write(doc, path)
    if not shape_name:
        with open(path, encoding="utf-8") as file:
            text = file.read()
        assert "PRODUCT('NO NAME','NO NAME'" in text
        with open(path, "w", encoding="utf-8") as file:
            file.write(text.replace("PRODUCT('NO NAME','NO NAME'", "PRODUCT('',''"))


def write_inch_cube(path) -> None:
    """A 25.4 mm cube in a file whose length unit is the inch."""
    doc, shapes = _new_doc()
    _name(shapes.AddShape(Box(25.4, 25.4, 25.4).wrapped, False), "Cube")
    _write(doc, path, unit="INCH")


def write_no_solids(path) -> None:
    """One flat face and nothing else."""
    doc, shapes = _new_doc()
    _name(shapes.AddShape(Face.make_rect(10, 10).wrapped, False), "Sheet")
    _write(doc, path)


def write_broken_step(path) -> None:
    with open(path, "wb") as file:
        file.write(b"ISO-10303-21;\nHEADER;\nthis is not STEP\n")
