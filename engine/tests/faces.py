"""Random flat faces with holes, each written as one polygon that runs to its holes over bridges, as OBJ has them.

All numbers are whole, so what is right can be told exactly.
"""
import math

Point = tuple[int, int]


def turn(a: Point, b: Point, c: Point) -> int:
    """Twice the area of the triangle, below 0 if it turns right."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def area(ring: list[Point]) -> int:
    """Twice the area, below 0 if the ring runs clockwise."""
    return sum(turn((0, 0), ring[i - 1], ring[i]) for i in range(len(ring)))


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


def _sides(ring: list[Point]) -> list[tuple[Point, Point]]:
    return [(ring[i - 1], ring[i]) for i in range(len(ring))]


def _is_on(p: Point, a: Point, b: Point) -> bool:
    return turn(a, b, p) == 0 and min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def _cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    """Whether the two sides cross, and don't only touch."""
    return _sign(turn(a, b, c)) * _sign(turn(a, b, d)) < 0 and _sign(turn(c, d, a)) * _sign(turn(c, d, b)) < 0


def _meet(a: Point, b: Point, c: Point, d: Point) -> bool:
    return _cross(a, b, c, d) or _is_on(a, c, d) or _is_on(b, c, d) or _is_on(c, a, b) or _is_on(d, a, b)


def _is_inside(p: Point, ring: list[Point]) -> bool:
    crossed = 0
    for a, b in _sides(ring):
        crossed += (a[1] <= p[1] < b[1] and turn(a, b, p) > 0) - (b[1] <= p[1] < a[1] and turn(a, b, p) < 0)
    return crossed != 0


def _is_simple(ring: list[Point]) -> bool:
    sides, n = _sides(ring), len(ring)
    return n >= 3 and area(ring) > 0 and all(turn(ring[i - 2], ring[i - 1], ring[i]) for i in range(n)) and not any(
        _meet(*sides[i], *sides[j]) for i in range(n) for j in range(i + 2, n) if (i, j) != (0, n - 1))


def _round(pick, x: float, y: float, size: float, count: int, grid: int) -> list[Point]:
    ring = []
    for i in range(count):
        way, far = 2 * math.pi * (i + 0.6 * pick.random()) / count, size * pick.uniform(0.35, 1)
        ring.append((round((x + far * math.cos(way)) / grid) * grid, round((y + far * math.sin(way)) / grid) * grid))
    return list(dict.fromkeys(ring))


def _is_between(before: Point, at: Point, after: Point, to: Point) -> bool:
    """Whether the way from a corner to another point begins inside of the face."""
    left_of_both = turn(before, at, to) > 0 and turn(at, after, to) > 0
    right_of_both = turn(before, at, to) <= 0 and turn(at, after, to) <= 0
    bend = turn(before, at, after)
    if bend == 0:  # a corner on a straight side, or the end of a bridge
        return left_of_both or (after[0] - at[0]) * (before[0] - at[0]) + (after[1] - at[1]) * (before[1] - at[1]) > 0
    return left_of_both if bend > 0 else not right_of_both


def random_face(pick, holes: int, grid: int) -> tuple[int, list[Point], bool] | None:
    """Twice its area, its one polygon, and whether a corner touches a bridge. None if these numbers gave no face."""
    outline = [(0, 0), (100, 0), (100, 100), (0, 100)] if pick.random() < 0.5 else _round(pick, 50, 50, 60, pick.randint(5, 12), grid)
    if not _is_simple(outline):
        return None
    rings = []
    for _ in range(40 * holes):
        x, y, size = pick.uniform(5, 95), pick.uniform(5, 95), pick.uniform(5, 30)
        if pick.random() < 0.5:
            x, y, wide, high = (max(1, round(value / grid)) * grid for value in (x, y, size, pick.uniform(5, 30)))
            ring = [(x, y), (x + wide, y), (x + wide, y + high), (x, y + high)]
        else:
            ring = _round(pick, x, y, size, pick.randint(3, 9), grid)
        if _is_simple(ring) and _is_inside(ring[0], outline) and not any(
            _meet(*a, *b) for other in (outline, *rings) for a in _sides(ring) for b in _sides(other)
        ) and not any(_is_inside(ring[0], other) or _is_inside(other[0], ring) for other in rings):
            rings.append(ring)
        if len(rings) == holes:
            break
    else:
        return None

    polygon, left, touches = outline, [ring[::-1] for ring in rings], False
    while left:
        ring = left[0]
        ways = [(i, j) for i in range(len(polygon)) for j in range(len(ring))]
        pick.shuffle(ways)
        for i, j in ways:
            a, b = polygon[i], ring[j]
            if not _is_between(polygon[i - 1], a, polygon[(i + 1) % len(polygon)], b) or not _is_between(ring[j - 1], b, ring[(j + 1) % len(ring)], a):
                continue
            if any(_cross(a, b, *side) or _is_on(a, *side) and a not in side or _is_on(b, *side) and b not in side
                   for other in (polygon, *left) for side in _sides(other)):
                continue
            # Corners that touch the bridge, with both of their sides on one side of it.
            on = [{_sign(turn(a, b, other[k - 1])), _sign(turn(a, b, other[(k + 1) % len(other)]))}
                  for other in (polygon, *left) for k, p in enumerate(other) if p not in (a, b) and _is_on(p, a, b)]
            if all(len(sides) == 1 and 0 not in sides for sides in on):
                break
        else:
            return None
        touches = touches or bool(on)
        polygon = polygon[:i + 1] + ring[j:] + ring[:j + 1] + polygon[i:]
        left = left[1:]
    start = pick.randrange(len(polygon))
    return area(outline) - sum(map(area, rings)), polygon[start:] + polygon[:start], touches
