"""Design sources shared by the engine tests."""

PLATE = '''from build123d import *
SIZES = {"width": 60.0, "depth": 40.0, "thickness": 6.0, "hole": 5.0, "spacing": 40.0}
CONNECTIONS = []
POSES = {"start": {}, "extended": {}}
def build(s):
    plate = Box(s["width"], s["depth"], s["thickness"])
    for x in (-s["spacing"] / 2, s["spacing"] / 2):
        plate -= Pos(x, 0, 0) * Cylinder(s["hole"] / 2, s["thickness"] * 2)
    return {"plate": plate}
'''
