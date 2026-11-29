"""Regions in committed image coordinates."""

from dataclasses import dataclass

from pipe_engine.core.errors import invalid


def integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise invalid(f"{name} must be an integer >= {minimum}")
    return value


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def on_segment(a, b, c):
    return all(min(a[i], b[i]) <= c[i] <= max(a[i], b[i]) for i in range(2))


def intersects(a, b, c, d):
    ab_c, ab_d = cross(a, b, c), cross(a, b, d)
    cd_a, cd_b = cross(c, d, a), cross(c, d, b)
    return ((ab_c * ab_d < 0 and cd_a * cd_b < 0)
            or (ab_c == 0 and on_segment(a, b, c))
            or (ab_d == 0 and on_segment(a, b, d))
            or (cd_a == 0 and on_segment(c, d, a))
            or (cd_b == 0 and on_segment(c, d, b)))


@dataclass(frozen=True)
class Region:
    kind: str
    bounds: tuple
    points: tuple = ()

    def payload(self):
        if self.kind == "polygon":
            return {"type": self.kind, "points": [list(point) for point in self.points]}
        if self.kind == "rectangle":
            return dict(type=self.kind, **dict(zip(("x", "y", "width", "height"), self.bounds)))
        return {"type": self.kind}


def parse_region(spec, width, height):
    if spec is None:
        return Region("full", (0, 0, width, height))
    if not isinstance(spec, dict):
        raise invalid("region must be an object")
    kind = spec.get("type")
    if kind == "full":
        return Region(kind, (0, 0, width, height))
    if kind == "rectangle":
        x, y = (integer(spec.get(key), key) for key in ("x", "y"))
        w, h = (integer(spec.get(key), key, 1) for key in ("width", "height"))
        if x + w > width or y + h > height:
            raise invalid("Rectangle is outside the image")
        return Region(kind, (x, y, w, h))
    if kind != "polygon":
        raise invalid("region.type must be full, rectangle or polygon")
    raw = spec.get("points")
    if not isinstance(raw, list) or len(raw) < 3:
        raise invalid("Polygon requires at least three points")
    points = []
    for point in raw:
        if not isinstance(point, list) or len(point) != 2:
            raise invalid("Polygon points must be [x, y]")
        x, y = integer(point[0], "x"), integer(point[1], "y")
        if x >= width or y >= height:
            raise invalid("Polygon is outside the image")
        points.append((x, y))
    if len(set(points)) != len(points):
        raise invalid("Polygon contains duplicate vertices")
    edges = list(zip(points, points[1:] + points[:1]))
    if not sum(a[0] * b[1] - a[1] * b[0] for a, b in edges):
        raise invalid("Polygon must enclose an area")
    for i, (a, b) in enumerate(edges):
        c = edges[i - 1][0]
        if cross(c, a, b) == 0 and (on_segment(c, a, b) or on_segment(a, b, c)):
            raise invalid("Polygon contains overlapping edges")
        for j in range(i + 2, len(edges)):
            if (i, j) != (0, len(edges) - 1) and intersects(a, b, *edges[j]):
                raise invalid("Polygon intersects itself")
    xs, ys = zip(*points)
    return Region(kind, (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1),
                  tuple(points))
