"""Makes the model files in this folder with the real engine. Run it in app/ with
../engine/.venv/bin/python src/view/fixtures/make.py"""
from pathlib import Path
from tempfile import TemporaryDirectory

from build123d import Compound, Edge, Vertex, export_gltf
from ftccad_engine.design import Design, to_compound
from ftccad_engine.worker import _handle

HEAD = """from build123d import *
SIZES = {}
CONNECTIONS = []
POSES = {"start": {}, "extended": {}}
def build(s):
"""
DESIGNS = {
    "plate": (Path(__file__).parents[2] / "lib/plate.py").read_text(),
    # A line of its own in the pin, before the arm.
    "loose-line": HEAD + """    pin = Compound(children=[Cylinder(3, 20), Edge.make_line((0, 0, 20), (0, 0, 40))])
    return {"plate": Box(60, 40, 6), "pin": pin, "arm": Pos(0, 40, 0) * Box(10, 50, 4)}
""",
    "loose-points": HEAD + """    block = Compound(children=[Box(10, 20, 30), Vertex(30, 0, 0), Vertex(0, 30, 0)])
    return {"block": block, "plate": Pos(0, 0, -20) * Box(60, 40, 6)}
""",
    # Faces, a line and a point in one mesh of the file.
    "loose-mixed": HEAD + """    line, point = Edge.make_line((0, 0, 20), (0, 0, 40)), Vertex(30, 0, 0)
    return {"block": Compound([Box(10, 20, 30).solid(), line, point]), "plate": Pos(0, 0, -20) * Box(60, 40, 6)}
""",
    # Parts in parts, turned and repeated, with and without a colour.
    "nested": HEAD + """    wheel = Cylinder(10, 4) - Cylinder(2, 10)
    wheel.color = Color("orange")
    axle = Compound(children=[Pos(0, 0, 20) * wheel, Pos(0, 0, -20) * wheel, Cylinder(2, 44)])
    sides = Compound(children=[Pos(30, 0, 0) * axle, Pos(-30, 0, 0) * Rot(0, 30, 0) * axle])
    return {"base": Box(80, 10, 10), "drive": Pos(0, 50, 0) * sides}
""",
}

folder = Path(__file__).parent
for name, source in DESIGNS.items():
    with TemporaryDirectory() as out:
        _handle({"op": "run", "source": source, "sizes": None, "out_dir": out})
        (folder / f"{name}.glb").write_bytes((Path(out) / "model.glb").read_bytes())

# The engine refuses this as a design ("Part 'loose' has no volume."), so it is written directly.
loose = Compound([Edge.make_line((0, 0, 0), (0, 0, 40)), Vertex(30, 0, 0)])
export_gltf(to_compound(Design({}, {"loose": loose}, [], {})), str(folder / "only-loose.glb"), binary=True,
            linear_deflection=0.1, angular_deflection=0.3)
