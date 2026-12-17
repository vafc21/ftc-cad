import pytest
from build123d import (Align, Axis, Box, Cylinder, GeomType, Pos, Rotation, Solid, export_step,
                       import_step)
from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideAngle

from ftccad_engine.design import Design, build_design
from ftccad_engine.measure import measure
from designs import PLATE


def design_of(**parts) -> Design:
    return Design(sizes={}, parts=parts, connections=[], poses={"start": {}, "extended": {}})


def plate():
    return Box(60, 40, 6) - Pos(-20, 0, 0) * Cylinder(2.5, 12) - Pos(20, 0, 0) * Cylinder(2.5, 12)


def test_plate_report():
    r = measure(build_design(PLATE))
    assert r["total_size"] == [60, 40, 6]
    assert r["parts"][0]["volume"] == pytest.approx(14164.381, abs=0.01)
    assert sorted(h["center"][0] for h in r["holes"]) == [-20, 20]
    assert {h["diameter"] for h in r["holes"]} == {5.0} and {h["depth"] for h in r["holes"]} == {6.0}


def test_report_shape():
    r = measure(build_design(PLATE))
    assert r["sizes"]["width"] == 60.0
    assert r["poses"] == ["start", "extended"] and r["connections"] == 0
    p = r["parts"][0]
    assert (p["name"], p["size"], p["valid"]) == ("plate", [60, 40, 6], True)
    h = r["holes"][0]
    assert h["part"] == "plate" and h["axis"] == [0, 0, 1] and h["center"][1:] == [0, 0]


def test_size_override():
    assert {h["diameter"] for h in measure(build_design(PLATE, {"hole": 9}))["holes"]} == {9.0}


def test_boss_is_not_a_hole():
    # plate plus an outward cylinder: still 2 holes
    p = plate() + Pos(0, 0, 3) * Cylinder(4, 5)
    assert len(measure(design_of(p=p))["holes"]) == 2


def cylinder_faces(shape):
    return [f for f in shape.faces() if f.geom_type == GeomType.CYLINDER]


def test_rounded_corner_is_not_a_hole():
    # plate with 4 filleted vertical edges, and an L-shaped plate with an inside corner fillet
    flat = plate()
    corners = flat.edges().filter_by(Axis.Z).filter_by(lambda e: abs(e.center().X) > 25)
    rounded = flat.fillet(5, corners)
    assert len(cylinder_faces(rounded)) == 6  # 4 rounded corners + 2 hole walls
    ell = Box(40, 40, 6) + Pos(30, -10, 0) * Box(20, 20, 6)
    inside = ell.edges().filter_by(Axis.Z).filter_by(lambda e: abs(e.center().X - 20) < 1e-6 and abs(e.center().Y) < 1e-6)
    assert len(inside) == 1
    ell = ell.fillet(4, inside) - Pos(-10, 0, 0) * Cylinder(2.5, 12) - Pos(10, 0, 0) * Cylinder(2.5, 12)
    assert len(cylinder_faces(ell)) == 3  # the fillet is concave: it faces an axis, like a hole
    holes = measure(design_of(rounded=rounded, ell=ell))["holes"]
    assert [h["part"] for h in holes] == ["rounded", "rounded", "ell", "ell"]


def test_hole_split_in_two_faces(tmp_path):
    # split every cylinder wall into quarter faces, save as STEP, load it back
    divider = ShapeUpgrade_ShapeDivideAngle(1.0)  # radians: a full hole wall is cut into several faces
    divider.Init(plate().wrapped)
    divider.Perform()
    split = Solid(divider.Result())
    before = len(cylinder_faces(plate()))
    assert len(cylinder_faces(split)) > before
    path = str(tmp_path / "plate.step")
    export_step(split, path)
    again = import_step(path)
    assert len(cylinder_faces(again)) > before
    holes = measure(design_of(plate=again))["holes"]
    assert len(holes) == 2
    assert {h["depth"] for h in holes} == {6.0} and {h["diameter"] for h in holes} == {5.0}


def test_blind_hole_depth_and_center():
    # 6 mm cylinder from z=2 to z=8 leaves a hole 3 deep in a box whose top is at z=5
    p = Box(30, 30, 10) - Pos(5, -4, 5) * Cylinder(3, 6)
    (h,) = measure(design_of(p=p))["holes"]
    assert h["diameter"] == 6.0 and h["depth"] == pytest.approx(3.0)
    assert h["center"] == pytest.approx([5, -4, 3.5])


def test_sideways_hole_axis_is_reported():
    p = Box(30, 30, 10) - Cylinder(2, 40).rotate(Axis.Y, 90)
    (h,) = measure(design_of(p=p))["holes"]
    assert h["axis"] == [1, 0, 0] and h["depth"] == 30.0


# The AI's design guide (server/src/ftccad_server/design_guide.md) tells the AI these two facts.

def test_one_hole_through_two_walls_is_listed_once_per_wall():
    channel = Box(40, 20, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
    for y in (-8.5, 8.5):
        channel += Pos(0, y, 0) * Box(40, 3, 20, align=(Align.CENTER, Align.CENTER, Align.MIN))
    channel -= Pos(0, 0, 12) * Rotation(90, 0, 0) * Cylinder(2, 40)
    holes = measure(design_of(channel=channel))["holes"]
    assert [(h["diameter"], h["center"], h["depth"]) for h in holes] == [
        (4.0, [0.0, -8.5, 12.0], 3.0), (4.0, [0.0, 8.5, 12.0], 3.0)]


def test_a_slot_across_the_middle_of_a_hole_gives_two_entries():
    block = Box(40, 40, 10) - Cylinder(2.5, 20) - Box(60, 8, 2)
    holes = measure(design_of(block=block))["holes"]
    assert [(h["diameter"], h["center"], h["depth"]) for h in holes] == [
        (5.0, [0.0, 0.0, -3.0], 4.0), (5.0, [0.0, 0.0, 3.0], 4.0)]


def test_a_slot_through_the_whole_hole_leaves_it_out():
    block = Box(40, 40, 10) - Cylinder(2.5, 20) - Box(60, 8, 20)
    assert measure(design_of(block=block))["holes"] == []
