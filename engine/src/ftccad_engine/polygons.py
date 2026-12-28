"""Flat polygons cut into triangles, for OBJ files.

A face with a hole is one polygon too: it runs to the hole over a bridge, around it, and back over the same bridge.
So the bridge's corners are in it twice, and other corners can touch it. A wrong cut there closes the hole, which
looks like a plain face. That is why a cut counts only if it is proven right, and else there is none.
"""
from __future__ import annotations

import numpy as np

# Shares of the model's size. Files round their numbers: 3 digits after the point of a 100 mm part are 1 in 200,000.
CLOSE = 1.5e-5  # points nearer than this are at one place, or on one line
WRONG = 3e-5  # a triangle that is turned over counts from this height on: 0.003 mm in a part of 100 mm

_AT_ONCE = 256  # points that are looked at together


def cut_all(points: np.ndarray, size: float) -> list[np.ndarray | None]:
    """The triangles of each of these polygons [polygon, corner, axis], as numbers of its corners; None if none are right.

    size: how large the whole model is.
    """
    count = points.shape[1]
    fan = np.stack([np.zeros(count - 2, int), np.arange(1, count - 1), np.arange(2, count)], 1)
    return [fan if is_fan else _cut(polygon, size) for polygon, is_fan in zip(points, _are_fans(points, CLOSE * size))]


def _are_fans(points: np.ndarray, close: float) -> np.ndarray:
    """Which of the polygons are right as triangles around their first corner, as all without an inward corner are."""
    ways = points[:, 1:] - points[:, :1]
    normals = np.cross(ways[:, :-1], ways[:, 1:])
    fronts = normals.sum(axis=1)
    length = np.linalg.norm(fronts, axis=1)
    fronts /= np.maximum(length, 1e-300)[:, None]
    turns = np.einsum("ijk,ik->ij", normals, fronts)
    far = np.linalg.norm(ways, axis=2)
    longest = np.maximum(np.maximum(far[:, :-1], far[:, 1:]), np.linalg.norm(ways[:, 1:] - ways[:, :-1], axis=2))
    # All corners are left of the first side, and none comes back to the first corner or jumps over it: so the polygon
    # goes round once.
    left = np.einsum("ijk,ik->ij", np.cross(ways[:, :1], ways), fronts)
    jumps = (np.einsum("ijk,ijk->ij", ways[:, :-1], ways[:, 1:]) < 0) & (turns <= close * longest)
    return ((length > close * far.max(axis=1)) & (far > close).all(axis=1) & ~jumps.any(axis=1)
            & (turns >= -close * longest).all(axis=1) & (left >= -close * far[:, :1]).all(axis=1))


def _cut(points: np.ndarray, size: float) -> np.ndarray | None:
    close, wrong = CLOSE * size, WRONG * size
    count = len(points)
    points = points - points[0]
    normal = np.cross(points[1:-1], points[2:]).sum(axis=0)
    drop = int(np.abs(normal).argmax())  # look at it along the axis it faces most, from the front
    if abs(normal[drop]) <= close * np.abs(points).max():  # it faces nowhere: a line, or crossed
        return _fan_of_a_line(points, wrong)
    flat = np.delete(points, drop, axis=1)
    if (normal[drop] > 0) == (drop == 1):  # X and Z, without Y, turn the other way
        flat[:, 0] *= -1
    left, found, at = np.arange(count), [], 0
    while len(left) > 3:
        at = _ear(flat[left], at, close)
        found.append((left[at - 1], left[at], left[(at + 1) % len(left)]))
        left = np.delete(left, at)
        at = max(0, at - 1)
    triangles = np.array([*found, left])
    return triangles if _is_right(flat, triangles, close, wrong) else None


def _fan_of_a_line(points: np.ndarray, wrong: float) -> np.ndarray | None:
    along = points[np.abs(points).max(axis=1).argmax()]
    if np.linalg.norm(np.cross(points, along), axis=1).max() > wrong * np.linalg.norm(along):
        return None
    return np.array([(0, i, i + 1) for i in range(1, len(points) - 1)])


def _neighbours(flat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The corner before and the one after each corner."""
    order = np.arange(-1, len(flat) + 1) % len(flat)
    return flat[order[:-2]], flat[order[2:]]


def _heights(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Of triangles over their longest side; below 0 for one that turns right."""
    ab, bc, ca = b - a, c - b, a - c
    longest = np.sqrt(np.maximum(np.maximum((ab * ab).sum(-1), (bc * bc).sum(-1)), (ca * ca).sum(-1)))
    return (ab[:, 0] * bc[:, 1] - ab[:, 1] * bc[:, 0]) / np.maximum(longest, 1e-300)


def _beside(a: np.ndarray, b: np.ndarray, points: np.ndarray) -> np.ndarray:
    """How far to the left of the line from a to b the points are."""
    (ax, ay), (bx, by) = a.tolist(), b.tolist()
    x, y = bx - ax, by - ay
    return (x * (points[..., 1] - ay) - y * (points[..., 0] - ax)) / max((x * x + y * y) ** 0.5, 1e-300)


def _ear(flat: np.ndarray, start: int, close: float) -> int:
    """The number of a corner that can be cut off: nothing of the polygon is in the triangle with its neighbours."""
    before, after = _neighbours(flat)
    heights = _heights(before, flat, after)
    # Where the polygon reaches into a triangle, it has a corner there that points inwards.
    inward = heights <= close
    others, neighbours = flat[inward], (before[inward], after[inward])
    outward = (~inward).nonzero()[0]
    first = np.searchsorted(outward, start)
    for i in (*outward[first:], *outward[:first]):
        a, b, c = before[i], flat[i], after[i]
        sides = ((a, b), (b, c), (c, a))
        inside = [_beside(*side, others) for side in sides]
        depth = np.minimum(np.minimum(inside[0], inside[1]), inside[2])
        if (depth > close).any():
            continue
        for k in (depth >= -close).nonzero()[0]:  # on the edge of the triangle
            if min(np.abs(others[k] - corner).max() for corner in (a, b, c)) <= close:
                continue  # the other end of a bridge
            side = sides[int(np.argmin([way[k] for way in inside]))]
            if max(_beside(*side, near[k]) for near in neighbours) > close:
                break  # it goes on into the triangle
        else:
            return int(i)
    return int(np.abs(heights).argmin())  # a straight corner or the end of a bridge; else there is no right cut


def _is_right(flat: np.ndarray, triangles: np.ndarray, close: float, wrong: float) -> bool:
    """Whether the triangles cover what is inside the polygon once, and nothing else.

    They have the polygon's area, counted with their turns. So it is enough that none is turned over, and that the
    polygon goes round each of them once: twice is a hole that was written as another outside.
    """
    corners = flat[triangles]
    heights = _heights(corners[:, 0], corners[:, 1], corners[:, 2])
    if not heights.min() >= -wrong:
        return False
    thick = heights > close
    triangles, corners = triangles[thick], corners[thick]
    middles = corners.sum(axis=1) / 3
    which, side = ((triangles[:, [1, 2, 0]] - triangles) % len(flat) == 1).nonzero()  # the polygon's own sides
    on = (corners[which, side] + corners[which, (side + 1) % 3]) / 2
    return bool((_rounds(flat, np.concatenate([middles, on + (middles[which] - on) * 1e-3])) == 1).all())


def _rounds(flat: np.ndarray, points: np.ndarray) -> np.ndarray:
    """How often the polygon goes round each of the points."""
    after = _neighbours(flat)[1]
    along, rounds = after - flat, [np.empty(0, int)]
    for i in range(0, len(points), _AT_ONCE):
        x, y = points[i:i + _AT_ONCE, :1], points[i:i + _AT_ONCE, 1:]
        left = along[:, 0] * (y - flat[:, 1]) - along[:, 1] * (x - flat[:, 0])
        from_below, to_above = flat[:, 1] <= y, after[:, 1] > y
        rounds.append((from_below & to_above & (left > 0)).sum(axis=1) - (~from_below & ~to_above & (left < 0)).sum(axis=1))
    return np.concatenate(rounds)
