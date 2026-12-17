from pathlib import Path

from ftccad_engine.design import build_design

START_DESIGN = Path(__file__).parents[2] / "server/src/ftccad_server/start_design.py.txt"


def test_start_design_is_valid():
    design = build_design(START_DESIGN.read_text(encoding="utf-8"))
    assert list(design.parts) == ["start_here"]
    size = design.parts["start_here"].bounding_box().size
    assert (round(size.X, 6), round(size.Y, 6), round(size.Z, 6)) == (10, 10, 10)
