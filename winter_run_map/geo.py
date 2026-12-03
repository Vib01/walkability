"""Tiny geometry helpers (no GIS dependencies). Good to ~1 m at St. John's scale."""
import math

LAT0 = 47.56
_KX = 111_320 * math.cos(math.radians(LAT0))
_KY = 110_540


def to_xy(lon, lat):
    return lon * _KX, lat * _KY


def dist_m(a, b):
    """Distance between two (lon, lat) points in metres."""
    ax, ay = to_xy(*a)
    bx, by = to_xy(*b)
    return math.hypot(ax - bx, ay - by)


def _seg_dist_xy(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_line_dist_m(pt, line):
    """Min distance (m) from (lon, lat) point to a polyline [(lon, lat), ...]."""
    px, py = to_xy(*pt)
    xy = [to_xy(*c) for c in line]
    if len(xy) == 1:
        return math.hypot(px - xy[0][0], py - xy[0][1])
    return min(_seg_dist_xy(px, py, *xy[i], *xy[i + 1]) for i in range(len(xy) - 1))


def line_length_m(line):
    return sum(dist_m(line[i], line[i + 1]) for i in range(len(line) - 1))


def lines_of(geom):
    """Yield coordinate lists from LineString / MultiLineString geometry."""
    if not geom:
        return
    if geom["type"] == "LineString":
        yield geom["coordinates"]
    elif geom["type"] == "MultiLineString":
        yield from geom["coordinates"]


def round_geom(geom, nd=5):
    def r(c):
        return [round(c[0], nd), round(c[1], nd)]
    if geom["type"] == "LineString":
        return {"type": "LineString", "coordinates": [r(c) for c in geom["coordinates"]]}
    if geom["type"] == "MultiLineString":
        return {"type": "MultiLineString",
                "coordinates": [[r(c) for c in l] for l in geom["coordinates"]]}
    return geom
