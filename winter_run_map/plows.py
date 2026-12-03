"""Block 3: plow logger + matcher.

The City's AVL layer only shows where each plow is *right now*. Logging it
every couple of minutes during a storm builds the history that turns
"priority 2, probably clear" into "a sidewalk plow passed here at 14:05".
"""
import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

import requests

from . import config
from .geo import dist_m, lines_of, point_line_dist_m


# ---- logging --------------------------------------------------------------
def snapshot(session=None):
    s = session or requests.Session()
    r = s.get(f"{config.PLOW_LAYER}/query",
              params={"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson"},
              headers={"User-Agent": config.USER_AGENT}, timeout=30)
    r.raise_for_status()
    out = []
    for f in r.json().get("features", []):
        p, g = f["properties"], f.get("geometry")
        if not g or not p.get("LocationDateTime"):
            continue
        out.append({"vehicle": p.get("Description"), "type": p.get("VehicleType") or "",
                    "t": int(p["LocationDateTime"]) // 1000,
                    "lon": round(g["coordinates"][0], 6), "lat": round(g["coordinates"][1], 6),
                    "driving": p.get("isDriving")})
    return out


def read_log(path=None):
    path = path or config.PLOW_LOG
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def append_new(pings, path=None):
    path = path or config.PLOW_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = {(p["vehicle"], p["t"]) for p in read_log(path)}
    new = [p for p in pings if (p["vehicle"], p["t"]) not in seen]
    with open(path, "a", encoding="utf-8") as fh:
        for p in new:
            fh.write(json.dumps(p) + "\n")
    return new


def log_forever(every_s=120):
    print(f"Logging plows every {every_s}s to {config.PLOW_LOG} (Ctrl+C to stop)")
    while True:
        try:
            pings = snapshot()
            new = append_new(pings)
            stamp = datetime.now().strftime("%H:%M:%S")
            print(f"  {stamp}  {len(pings)} vehicles on map, {len(new)} new pings")
        except Exception as e:  # keep going through network blips
            print(f"  error: {e}")
        time.sleep(every_s)


def vehicle_types(pings):
    return Counter(p["type"] for p in pings)


def is_sidewalk_machine(vtype):
    v = (vtype or "").upper()
    return any(k in v for k in config.SIDEWALK_VEHICLE_KEYWORDS)


# ---- matching -------------------------------------------------------------
def _tracks(pings):
    """Per vehicle, yield (t, polyline) pieces: single pings plus short hops between pings."""
    byv = defaultdict(list)
    for p in pings:
        byv[p["vehicle"]].append(p)
    for v, ps in byv.items():
        ps.sort(key=lambda p: p["t"])
        for i, p in enumerate(ps):
            a = (p["lon"], p["lat"])
            yield p, [a]
            if i + 1 < len(ps):
                q = ps[i + 1]
                b = (q["lon"], q["lat"])
                if (q["t"] - p["t"] <= config.PLOW_TRACK_MAX_GAP_S
                        and 0 < dist_m(a, b) <= config.PLOW_TRACK_MAX_GAP_M):
                    yield q, [a, b]


def _cell(lon, lat, size=0.003):
    return int(lon // size), int(lat // size)


def last_pass_per_segment(segments, pings):
    """segments: GeoJSON features. Returns {OBJECTID: {"sidewalk": t, "street": t}}."""
    # grid index of segment vertices -> segment ids
    grid = defaultdict(set)
    geoms = {}
    for f in segments:
        oid = f["properties"]["OBJECTID"]
        geoms[oid] = list(lines_of(f["geometry"]))
        for line in geoms[oid]:
            for lon, lat in line:
                cx, cy = _cell(lon, lat)
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        grid[(cx + dx, cy + dy)].add(oid)
    result = {}
    for p, piece in _tracks(pings):
        kind = "sidewalk" if is_sidewalk_machine(p["type"]) else "street"
        cands = set()
        for lon, lat in piece:
            cands |= grid.get(_cell(lon, lat), set())
        for oid in cands:
            prev = result.get(oid, {}).get(kind)
            if prev is not None and prev >= p["t"]:
                continue
            near = False
            for line in geoms[oid]:
                if len(piece) == 1:
                    near = point_line_dist_m(piece[0], line) <= config.PLOW_MATCH_M
                else:  # a hop counts if any of the segment's vertices hugs it
                    near = any(point_line_dist_m(c, piece) <= config.PLOW_MATCH_M for c in line)
                if near:
                    break
            if near:
                result.setdefault(oid, {})[kind] = p["t"]
    return result


def fmt_t(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()
