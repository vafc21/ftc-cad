"""Measure a design: sizes, volumes, and the holes in each part."""
from __future__ import annotations

import math
from dataclasses import dataclass

from build123d import GeomType, Shape, Vector
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools

from .design import Design, to_compound

DIGITS = 4
LINE_TOLERANCE = 0.001  # mm: two axes closer than this are the same line
FULL_WALL = 0.99  # a hole wall must cover this share of its cylinder


def _r(value: float) -> float:
    return round(value, DIGITS) + 0.0  # + 0.0 turns -0.0 into 0.0


def _vec(v) -> list[float]:
    return [_r(v.X), _r(v.Y), _r(v.Z)]


@dataclass
class _Wall:
    """One cylindrical face that faces its own axis."""
    radius: float
    direction: tuple[float, float, float]  # unit axis, first non-zero part positive
    offset: tuple[float, float, float]     # point of the axis line nearest the origin
    start: float                           # extent along the axis, measured from the origin
    end: float
    area: float


def _canonical(direction: tuple[float, float, float]) -> bool:
    """True when the direction already has its first non-zero part positive."""
    for part in direction:
        if abs(part) > 1e-9:
            return part > 0
    return True


def _wall_of(face) -> _Wall | None:
    """The cylinder wall for a face that faces its own axis, else None."""
    adaptor = BRepAdaptor_Surface(face.wrapped)
    cylinder = adaptor.Cylinder()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
    on_face = adaptor.Value((u0 + u1) / 2, (v0 + v1) / 2)
    axis = cylinder.Axis()
    origin = (axis.Location().X(), axis.Location().Y(), axis.Location().Z())
    d = (axis.Direction().X(), axis.Direction().Y(), axis.Direction().Z())
    # The normal must point at the axis (a hole wall); a boss or rounded edge points away.
    point = Vector(on_face.X(), on_face.Y(), on_face.Z())
    to_axis = Vector(*origin) - point
    to_axis -= Vector(*d) * to_axis.dot(Vector(*d))
    if face.normal_at(point).dot(to_axis) <= 0:
        return None
    along = sum(o * c for o, c in zip(origin, d))  # origin's position along the axis
    start, end = along + v0, along + v1
    if not _canonical(d):
        d = (-d[0], -d[1], -d[2])
        start, end, along = -end, -start, -along
    offset = tuple(o - along * c for o, c in zip(origin, d))
    return _Wall(cylinder.Radius(), d, offset, start, end, face.area)


def _same_line(a: _Wall, b: _Wall) -> bool:
    return (
        abs(a.radius - b.radius) <= LINE_TOLERANCE
        and all(abs(x - y) <= 1e-6 for x, y in zip(a.direction, b.direction))
        and all(abs(x - y) <= LINE_TOLERANCE for x, y in zip(a.offset, b.offset))
    )


def _group_walls(walls: list[_Wall]) -> list[list[_Wall]]:
    """Walls on the same cylinder whose extents touch or overlap belong together."""
    groups: list[list[_Wall]] = []
    for wall in walls:
        touching = [
            g for g in groups
            if _same_line(g[0], wall)
            and any(wall.start <= o.end + LINE_TOLERANCE and o.start <= wall.end + LINE_TOLERANCE for o in g)
        ]
        merged = [wall] + [w for g in touching for w in g]
        groups = [g for g in groups if g not in touching] + [merged]
    return groups


def _holes_of(part_name: str, shape: Shape) -> list[dict]:
    walls = []
    for face in shape.faces():
        if face.geom_type == GeomType.CYLINDER:
            wall = _wall_of(face)
            if wall is not None:
                walls.append(wall)
    holes = []
    for group in _group_walls(walls):
        first = group[0]
        start = min(w.start for w in group)
        end = max(w.end for w in group)
        length = end - start
        if length <= 0 or sum(w.area for w in group) / (2 * math.pi * first.radius * length) < FULL_WALL:
            continue
        middle = (start + end) / 2
        center = [o + middle * c for o, c in zip(first.offset, first.direction)]
        holes.append({
            "part": part_name,
            "diameter": _r(2 * first.radius),
            "center": [_r(x) for x in center],
            "axis": [_r(x) for x in first.direction],
            "depth": _r(length),
        })
    return sorted(holes, key=lambda h: (h["center"], h["diameter"]))


def measure(design: Design) -> dict:
    """The report: sizes, overall size, each part, holes, poses, connection count."""
    parts, holes = [], []
    for name, shape in design.parts.items():
        parts.append({
            "name": name,
            "size": _vec(shape.bounding_box().size),
            "volume": _r(shape.volume),
            "valid": bool(shape.is_valid),
        })
        holes += _holes_of(name, shape)
    return {
        "sizes": {name: _r(value) for name, value in design.sizes.items()},
        "total_size": _vec(to_compound(design).bounding_box().size),
        "parts": parts,
        "holes": holes,
        "poses": list(design.poses),
        "connections": len(design.connections),
    }
