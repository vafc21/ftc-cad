import errno
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from build123d import export_step, import_step
from OCP.gp import gp_Pnt
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color
from OCP.STEPCAFControl import STEPCAFControl_Controller
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_ChildIterator
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

from assemblies import quiet_occt, write_three_part_step
from designs import PLATE
from ftccad_engine import assembly
from ftccad_engine.assembly import ImportProblem, merge_repeated_values, placement, read_step
from ftccad_engine.convert import convert
from ftccad_engine.design import build_design, to_compound
from ftccad_engine.export_robot import export_robot
from test_worker import worker  # noqa: F401  (the fixture)

TURNS = json.loads(
    (Path(__file__).resolve().parents[2] / "protocol" / "fixtures" / "robot" / "turns.json").read_text("utf-8")
)
SPACE = ("space", "There isn't enough space on this laptop for this file.")
SAVE_FAILED = ("export", "The file could not be saved.")
INTAKE_AT = {"at": [100, 0, 0], "turn": [0, 0, 90]}


@pytest.fixture(autouse=True)
def _quiet():
    """export_robot runs in this process here; in the worker OCCT's messages go to the log."""
    with quiet_occt():
        yield


@pytest.fixture
def plate(tmp_path) -> Path:
    """tests/designs.PLATE (60 x 40 x 6, centred) written as the export_step op writes it."""
    path = tmp_path / "plate.step"
    assert export_step(to_compound(build_design(PLATE)), str(path))
    return path


@pytest.fixture
def three_part(tmp_path) -> tuple[Path, Path]:
    """The three-part fixture's STEP and its converted folder."""
    step, folder = tmp_path / "three_part.step", tmp_path / "conv"
    folder.mkdir()
    write_three_part_step(step)
    convert(str(step), str(folder), lambda _stage: None)
    return step, folder


def _file_item(folder: Path, at=(0, 0, 0)) -> dict:
    return {"kind": "file", "name": "Drive base", "copy": str(folder), "at": list(at), "turn": [0, 0, 0]}


def _intake(plate: Path) -> dict:
    return {"kind": "subsystem", "name": "Intake", "step": str(plate), **INTAKE_AT}


@pytest.fixture
def whole(tmp_path, three_part, plate) -> tuple[Path, list[str]]:
    """The whole robot: the converted three-part file where it is, and the Intake placed; (STEP, stages)."""
    out, stages = tmp_path / "robot.step", []
    export_robot("Test robot", [_file_item(three_part[1]), _intake(plate)], str(out), stages.append)
    return out, stages


def _shape_labels(path: Path) -> tuple:
    """The STEP file read back, and every label under its shapes label (components and sub-shapes too)."""
    doc, _ = read_step(str(path))
    labels, children = [], TDF_ChildIterator(XCAFDoc_DocumentTool.ShapesLabel_s(doc.Main()), True)
    while children.More():
        labels.append(children.Value())
        children.Next()
    return doc, labels


def _name(label) -> str | None:
    name = TDataStd_Name()
    return name.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), name) else None


def names_in(path: Path) -> set[str]:
    """Every name of the shape labels of the STEP file at path."""
    _, labels = _shape_labels(path)
    return {name for name in map(_name, labels) if name is not None}


def _box(path: Path) -> list[float]:
    box = import_step(str(path)).bounding_box()
    return [box.min.X, box.min.Y, box.min.Z, box.max.X, box.max.Y, box.max.Z]


def _step_problems(path: Path) -> list[str]:
    """What is wrong with the file's structure: its sections, and references to entities it lacks."""
    text = path.read_text()
    problems = []
    if not text.startswith("ISO-10303-21;\nHEADER;") or "\nDATA;\n" not in text:
        problems.append("no header or DATA")
    if not text.endswith("ENDSEC;\nEND-ISO-10303-21;\n"):
        problems.append("no ENDSEC and END-ISO-10303-21 at the end")
    data = text[text.index("\nDATA;\n"):text.rindex("ENDSEC;")]
    numbers = re.findall(r"^#(\d+)\s*=", data, re.M)
    if len(numbers) != len(set(numbers)):
        problems.append("an entity number used twice")
    references = {n for n in re.findall(r"'(?:[^']|'')*'|#(\d+)", data) if n}
    if references - set(numbers):
        problems.append(f"{len(references - set(numbers))} references to missing entities")
    return problems


def _repeated_values(path: Path) -> int:
    """How many points and directions have the value of an earlier one."""
    values = Counter(
        re.sub(r"\s", "", match)
        for match in re.findall(r"=\s*((?:CARTESIAN_POINT|DIRECTION)\(''[^;]*);", path.read_text())
    )
    return sum(count - 1 for count in values.values())


@pytest.mark.parametrize("case", TURNS["cases"])
def test_placement_matches_the_shared_turn_cases(case):
    p = gp_Pnt(*case["point"]).Transformed(placement(case["at"], case["turn"]).Transformation())
    assert [p.X(), p.Y(), p.Z()] == pytest.approx(case["expected"], abs=1e-9)


def test_new_parts_only_puts_the_subsystem_at_its_place(tmp_path, plate):
    out, stages = tmp_path / "robot.step", []
    export_robot("Test robot", [_intake(plate)], str(out), stages.append)
    assert _box(out) == pytest.approx([80, -30, -3, 120, 30, 3], abs=0.1)
    assert "Intake" in names_in(out) and stages == ["place", "write"]


def test_whole_robot_keeps_names_repeats_and_adds_the_subsystem(whole):
    out, stages = whole
    text = out.read_text()
    assert text.count("MANIFOLD_SOLID_BREP") == 2 + 1  # Base plate, Wheel once, plate once
    assert len(import_step(str(out)).solids()) == 3 + 1
    assert {"Test robot", "Drive base", "Base plate", "Wheel", "Intake"} <= names_in(out)
    assert stages == ["open", "place", "write"]


def test_whole_robot_keeps_the_colours(whole):
    doc, labels = _shape_labels(whole[0])
    plate = next(label for label in labels if _name(label) == "Base plate")
    colour = Quantity_Color()
    assert any(XCAFDoc_DocumentTool.ColorTool_s(doc.Main()).GetColor_s(plate, kind, colour)
               for kind in (XCAFDoc_ColorGen, XCAFDoc_ColorSurf))
    assert (colour.Red(), colour.Green(), colour.Blue()) == pytest.approx((1, 0, 0), abs=1e-3)


def test_whole_robot_has_no_display_triangles(whole):
    assert not re.search(r"TRIANGULATED|TESSELLATED", whole[0].read_text())


def test_whole_robot_has_no_curves_on_faces_and_reads_back_valid(whole):
    # They made the real robot's STEP 4.2 times the original (767 MB); its own file has none.
    assert "PCURVE" not in whole[0].read_text()
    assert import_step(str(whole[0])).is_valid


def test_whole_robot_is_at_most_one_and_a_half_times_the_original(whole, three_part, plate):
    assert whole[0].stat().st_size <= 1.5 * (three_part[0].stat().st_size + plate.stat().st_size)


def test_whole_robot_writes_each_point_and_direction_once(whole):
    assert _repeated_values(whole[0]) == 0 and _step_problems(whole[0]) == []


def test_merging_keeps_the_shapes_names_and_repeats(tmp_path, three_part, plate, monkeypatch):
    unmerged, merged = tmp_path / "unmerged.step", tmp_path / "merged.step"
    with monkeypatch.context() as patch:
        patch.setattr(assembly, "merge_repeated_values", lambda _path: None)
        export_robot("Test robot", [_file_item(three_part[1]), _intake(plate)], str(unmerged), lambda _stage: None)
    assert _repeated_values(unmerged) > 0  # else this test shows nothing
    shutil.copyfile(unmerged, merged)
    merge_repeated_values(str(merged))

    assert _repeated_values(merged) == 0 and _step_problems(merged) == [] and _step_problems(unmerged) == []
    assert merged.stat().st_size < unmerged.stat().st_size
    assert _box(merged) == pytest.approx(_box(unmerged), abs=1e-6)
    assert len(import_step(str(merged)).solids()) == len(import_step(str(unmerged)).solids()) == 3 + 1
    assert names_in(merged) == names_in(unmerged)
    assert merged.read_text().count("MANIFOLD_SOLID_BREP") == unmerged.read_text().count("MANIFOLD_SOLID_BREP") == 3


MERGE_BEFORE = """ISO-10303-21;
HEADER;
FILE_NAME('Bolt #2;','',('#4'),(''),'','','');
ENDSEC;
DATA;
#1 = CARTESIAN_POINT('',(0.,0.,0.));
#2 = CARTESIAN_POINT('',(0.,0.,
  0.));
#3 = DIRECTION('',(0.,0.,1.));
#4 = DIRECTION('',(0.,0.,1.));
#5 = AXIS2_PLACEMENT_3D('',#2,#4,
  #3);
#6 = PRODUCT('Bolt #2; M3','it''s #4
 and #2;','',(#7,#2));
#7 = CARTESIAN_POINT('Named',(0.,0.,0.));
#8 = CARTESIAN_POINT('',(0.,0.,1.));
#9 = AXIS2_PLACEMENT_3D('',#8,#4,#3);
ENDSEC;
END-ISO-10303-21;
"""

MERGE_AFTER = """ISO-10303-21;
HEADER;
FILE_NAME('Bolt #2;','',('#4'),(''),'','','');
ENDSEC;
DATA;
#1 = CARTESIAN_POINT('',(0.,0.,0.));
#3 = DIRECTION('',(0.,0.,1.));
#5 = AXIS2_PLACEMENT_3D('',#1,#3,
  #3);
#6 = PRODUCT('Bolt #2; M3','it''s #4
 and #2;','',(#7,#1));
#7 = CARTESIAN_POINT('Named',(0.,0.,0.));
#8 = CARTESIAN_POINT('',(0.,0.,1.));
#9 = AXIS2_PLACEMENT_3D('',#8,#3,#3);
ENDSEC;
END-ISO-10303-21;
"""


def test_merging_rewrites_references_over_several_lines_and_leaves_text_alone(tmp_path):
    # #2 is #1 written over two lines; a point with a name, and a point that only looks alike, stay.
    path = tmp_path / "small.step"
    path.write_text(MERGE_BEFORE)
    merge_repeated_values(str(path))
    assert path.read_text() == MERGE_AFTER
    assert sorted(p.name for p in tmp_path.iterdir()) == ["small.step"]


def test_a_file_with_nothing_to_merge_is_left_as_it_is(tmp_path):
    path = tmp_path / "small.step"
    path.write_text(MERGE_AFTER)
    before = path.stat().st_mtime_ns
    merge_repeated_values(str(path))
    assert path.read_text() == MERGE_AFTER and path.stat().st_mtime_ns == before


def test_a_file_that_ends_inside_its_data_is_refused_and_kept(tmp_path):
    path = tmp_path / "small.step"
    path.write_text(MERGE_BEFORE[:MERGE_BEFORE.index("#9")])
    with pytest.raises(RuntimeError):
        merge_repeated_values(str(path))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["small.step"]


def test_a_moved_file_item_moves_its_whole_tree(tmp_path, three_part):
    out = tmp_path / "robot.step"
    export_robot("Test robot", [_file_item(three_part[1], at=(0, 0, 100))], str(out), lambda _stage: None)
    before = _box(three_part[0])
    assert _box(out) == pytest.approx([*before[:2], before[2] + 100, *before[3:5], before[5] + 100], abs=0.1)


def test_the_step_settings_are_put_back(tmp_path, plate):
    STEPCAFControl_Controller.Init_s()
    settings = {"write.step.tessellated": "On", "write.surfacecurve.mode": "On", "write.step.unit": "INCH"}
    defaults = {name: Interface_Static.CVal_s(name) for name in settings}
    try:
        for name, value in settings.items():
            assert Interface_Static.SetCVal_s(name, value)
        export_robot("Test robot", [_intake(plate)], str(tmp_path / "robot.step"), lambda _stage: None)
        assert {name: Interface_Static.CVal_s(name) for name in settings} == settings
    finally:
        for name, value in defaults.items():
            Interface_Static.SetCVal_s(name, value)


def test_an_unwritable_path_is_an_export_error(tmp_path, plate):
    with pytest.raises(ImportProblem) as problem:
        export_robot("Test robot", [_intake(plate)], str(tmp_path / "missing" / "robot.step"), lambda _stage: None)
    assert (problem.value.kind, problem.value.message) == ("export", "The file could not be saved.")


def test_nothing_to_export(worker, tmp_path):  # noqa: F811
    out = tmp_path / "robot.step"
    reply = worker().request({"op": "export_robot", "name": "Test robot", "path": str(out), "items": []})
    assert reply == {"ok": False, "error": {"kind": "export", "message": "There is nothing to export.", "line": None}}
    assert not out.exists()


def test_worker_export_robot_sends_stages_then_ok(worker, tmp_path, three_part, plate):  # noqa: F811
    out = tmp_path / "robot.step"
    request = {"op": "export_robot", "name": "Test robot", "path": str(out),
               "items": [_file_item(three_part[1]), _intake(plate)]}
    stages, reply = worker().request_with_stages(request)
    assert stages == ["open", "place", "write"] and reply == {"ok": True}
    assert len(import_step(str(out)).solids()) == 3 + 1


def test_a_robot_that_cant_be_written_says_space_only_on_a_full_disk(tmp_path, plate, monkeypatch):
    path = str(tmp_path / "missing" / "robot.step")  # OCCT can't write there, as on a full disk
    for free, told in [(0, SPACE), (10**12, SAVE_FAILED)]:
        monkeypatch.setattr(assembly.shutil, "disk_usage", lambda _path: SimpleNamespace(total=10**12, used=0, free=free))
        with pytest.raises(ImportProblem) as problem:
            export_robot("Test robot", [_intake(plate)], path, lambda _stage: None)
        assert (problem.value.kind, problem.value.message) == told


@pytest.mark.parametrize(("error", "told"), [(errno.ENOSPC, SPACE), (errno.EACCES, SAVE_FAILED)])
def test_a_merge_that_cant_be_written_says_space_only_on_a_full_disk(tmp_path, monkeypatch, error, told):
    path = tmp_path / "small.step"
    path.write_text(MERGE_BEFORE)

    def fail(*_args):
        raise OSError(error, os.strerror(error))

    monkeypatch.setattr(assembly.os, "replace", fail)
    with pytest.raises(ImportProblem) as problem:
        merge_repeated_values(str(path))
    assert (problem.value.kind, problem.value.message) == told
    assert sorted(p.name for p in tmp_path.iterdir()) == ["small.step"]
