"""Block 8: loop builder. Real routes on the real street/path network.

The graph is OpenStreetMap's walkable network. Each edge is tagged with the City
sidewalk segment it runs along (if any) or the groomed trail it is part of.
Routing prefers cleared surfaces. This module does all the geometry, so the
agent (Block 9) only ever describes routes that came out of here.
"""
import math
import pickle
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import networkx as nx

from . import build_map, config, plows, score
from .geo import dist_m, line_length_m, lines_of, point_line_dist_m, to_xy

WALK_RAW = config.RAW / "walk_osm.json"
GRAPH_PKL = config.DATA / "walk_graph.pkl"
ROUTES = config.DATA / "routes"
GRAPH_VERSION = 3  # 2: elevation + grades, 3: trail edges

WALK_QUERY = (
    '[out:json][timeout:240];'
    'way["highway"~"^(footway|path|pedestrian|steps|track|cycleway|residential|living_street|'
    'unclassified|tertiary|tertiary_link|secondary|secondary_link|primary|primary_link|service)$"]'
    '["access"!~"private|no"]["foot"!~"no"]["service"!~"driveway|parking_aisle|drive-through"]'
    '({s},{w},{n},{e});out body geom;'
)
WALK_BBOX = (47.49, -52.82, 47.64, -52.64)

# Cost multiplier per surface status (lower = preferred).
COST = {
    "plowed": 1.0, "likely": 1.1, "groomed": 1.15, "program": 1.0,
    "progress": 2.0, "not_yet": 6.0, "ongoing": 8.0,
}
UNPLANNED_COST = {"storm": 3.0, "calm": 1.4}   # streets/paths not in the City program
GOOD = {"plowed", "likely", "groomed", "program"}
TRAIL_MODE_DISCOUNT = 0.45  # "Trails" option: a trail metre costs under half a street metre
UNPAVED = {"gravel", "fine_gravel", "unpaved", "ground", "dirt", "earth", "compacted", "grass", "wood", "mud", "rock", "pebblestone"}
_TRAIL_NAME = re.compile(r"trail|walk\b|path\b|river|pond|concourse|railway|shared use|\bsup\b|loop|lookout|brook|wetland|arboretum", re.I)


def is_trail(tags):
    """Paths, tracks, unpaved walkways and the named Grand Concourse-style walkways - not sidewalks."""
    if tags.get("footway") in ("sidewalk", "crossing", "traffic_island", "access_aisle"):
        return False
    h = tags.get("highway")
    if h in ("path", "track", "bridleway"):
        return True
    if h in ("footway", "cycleway", "pedestrian"):
        return tags.get("surface") in UNPAVED or bool(_TRAIL_NAME.search(tags.get("name", "")))
    return False


def snowy(cond, at, bare_trails=None):
    """Are ungroomed trails snow-covered? The runner can say so; otherwise winter months or a storm."""
    if bare_trails is not None:
        return not bare_trails
    return cond["storm_end"] is not None or datetime.fromtimestamp(at).month in config.WINTER_MONTHS
MATCH_M = 20


# ---- fetch + graph build ------------------------------------------------------
def fetch_walk():
    import json
    from .fetch_trails import _overpass
    s, w, n, e = WALK_BBOX
    els = _overpass(WALK_QUERY.format(s=s, w=w, n=n, e=e))
    config.RAW.mkdir(parents=True, exist_ok=True)
    WALK_RAW.write_text(json.dumps({"elements": els}), encoding="utf-8")
    print(f"  walk network: {len(els)} OSM ways -> {WALK_RAW.relative_to(config.ROOT)}")


class _Index:
    """Grid index of polylines for 'what's within X m of this point'."""

    def __init__(self, items, cell=0.002):
        self.cell, self.grid, self.items = cell, defaultdict(list), items
        for i, (_, line) in enumerate(items):
            seen = set()
            for lon, lat in _densify(line, 50):
                k = (int(lon // cell), int(lat // cell))
                if k not in seen:
                    seen.add(k)
                    self.grid[k].append(i)

    def nearest(self, pt, max_m):
        cx, cy = int(pt[0] // self.cell), int(pt[1] // self.cell)
        best, best_d = None, max_m
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self.grid.get((cx + dx, cy + dy), ()):
                    d = point_line_dist_m(pt, self.items[i][1])
                    if d <= best_d:
                        best, best_d = self.items[i][0], d
        return best


def _densify(line, step_m):
    out = [line[0]]
    for a, b in zip(line, line[1:]):
        n = max(1, int(dist_m(a, b) // step_m))
        for k in range(1, n + 1):
            out.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
    return out


def _along(line, frac):
    """Point at a fraction of a polyline's length."""
    total = line_length_m(line)
    target, run = total * frac, 0.0
    for a, b in zip(line, line[1:]):
        d = dist_m(a, b)
        if run + d >= target and d > 0:
            t = (target - run) / d
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        run += d
    return line[-1]


def _match(line, index):
    """The feature an edge runs *along*: 2 of 3 sample points must agree."""
    hits = Counter(index.nearest(_along(line, f), MATCH_M) for f in (0.25, 0.5, 0.75))
    hits.pop(None, None)
    if hits:
        key, n = hits.most_common(1)[0]
        if n >= 2 or (n == 1 and line_length_m(line) < 40):
            return key
    return None


def build_graph(walk_elements, program_feats, trail_feats):
    use = Counter()
    for w in walk_elements:
        for nd in w["nodes"]:
            use[nd] += 1
        use[w["nodes"][0]] += 1
        use[w["nodes"][-1]] += 1

    sw_index = _Index([(f["properties"]["OBJECTID"], l) for f in program_feats for l in lines_of(f["geometry"])])
    tr_index = _Index([(f["properties"]["trail"], l) for f in trail_feats for l in lines_of(f["geometry"])])
    seg_props = {f["properties"]["OBJECTID"]: f["properties"] for f in program_feats}

    G = nx.Graph()
    for w in walk_elements:
        geom = w.get("geometry") or []
        if len(geom) != len(w["nodes"]) or len(geom) < 2:
            continue
        tags = w.get("tags", {})
        coords = [(p["lon"], p["lat"]) for p in geom]
        start = 0
        for i in range(1, len(coords)):
            if use[w["nodes"][i]] > 1 or i == len(coords) - 1:
                u, v, piece = w["nodes"][start], w["nodes"][i], coords[start:i + 1]
                start = i
                if u == v:
                    continue
                length = line_length_m(piece)
                if G.has_edge(u, v) and G.edges[u, v]["length"] <= length:
                    continue
                oid = _match(piece, sw_index)
                trail = None if oid else _match(piece, tr_index)
                p = seg_props.get(oid, {})
                G.add_edge(u, v, length=length, coords=piece, name=tags.get("name", ""),
                           highway=tags.get("highway", ""), lit=tags.get("lit") == "yes",
                           oid=oid, priority=str(p.get("Priority") or "4") if oid else None,
                           steep=p.get("Steep") == "Y", trail=trail,
                           is_trail=is_trail(tags), surface=tags.get("surface", ""))
                G.nodes[u]["xy"], G.nodes[v]["xy"] = piece[0], piece[-1]
    # keep the largest connected piece so every start can reach every turnaround
    big = max(nx.connected_components(G), key=len)
    G = G.subgraph(big).copy()
    G.graph["version"] = GRAPH_VERSION
    return G


def add_elevation(G, fetch=True):
    """Elevation at every node (+ midpoint of long edges) and an average grade per edge."""
    """Elevation profile along every edge (every ~20 m) from the City's terrain grid."""
    from . import elevation
    if not fetch and not elevation.DEM_NPY.exists():
        G.graph["elevation"] = False
        return G
    if not elevation.DEM_NPY.exists():
        print("  downloading the City's terrain model for the walking area (once, ~25 MB)...")
    grid, meta = elevation.ensure(WALK_BBOX)
    profiles, flat = [], []
    for u, v, d in G.edges(data=True):
        pts = _densify(d["coords"], 20)
        profiles.append((u, v, d, len(flat), len(pts)))
        flat.extend(pts)
    vals = elevation.sample_grid(grid, meta, flat)
    have = 0
    for u, v, d, i, n in profiles:
        prof = vals[i:i + n]
        if any(p is None for p in prof):
            d["ele_profile"], d["grade"] = None, 0.0
            continue
        have += 1
        d["ele_profile"] = prof  # ordered along d["coords"]
        d["grade"] = min(0.3, sum(abs(b - a) for a, b in zip(prof, prof[1:])) / max(d["length"], 5))
    for n in G.nodes:
        G.nodes[n]["ele"] = elevation.sample_grid(grid, meta, [G.nodes[n]["xy"]])[0]
    G.graph["elevation"] = have > 0.5 * G.number_of_edges()
    return G


def load_graph(rebuild=False):
    import json
    if config.READ_ONLY:  # hosted snapshot: the graph was built before deploying, just load it
        with open(GRAPH_PKL, "rb") as fh:
            G = pickle.load(fh)
        if G.graph.get("version") != GRAPH_VERSION:
            raise RuntimeError("Deployed route graph is out of date: rebuild locally and redeploy.")
        return G
    sources = [WALK_RAW, config.RAW / "sidewalks.geojson", config.RAW / "trails.geojson"]
    if not WALK_RAW.exists():
        raise FileNotFoundError("No walk network yet. Run: python run.py fetch-walk")
    newest = max(p.stat().st_mtime for p in sources if p.exists())
    if not rebuild and GRAPH_PKL.exists() and GRAPH_PKL.stat().st_mtime >= newest:
        with open(GRAPH_PKL, "rb") as fh:
            G = pickle.load(fh)
        if G.graph.get("version") == GRAPH_VERSION:
            if not G.graph.get("elevation"):  # an earlier build couldn't get terrain: try again
                try:
                    add_elevation(G)
                    with open(GRAPH_PKL, "wb") as fh:
                        pickle.dump(G, fh)
                except Exception as e:
                    print(f"  ! elevation still unavailable ({e})")
            return G
    t0 = time.time()
    walk = json.loads(WALK_RAW.read_text(encoding="utf-8"))["elements"]
    G = build_graph(walk, build_map.program_segments(), build_map._load("trails")["features"])
    try:
        add_elevation(G)
    except Exception as e:  # routing still works without it, just no climb numbers
        print(f"  ! elevation unavailable ({e}); hills fall back to the City's steep flag")
        add_elevation(G, fetch=False)
    with open(GRAPH_PKL, "wb") as fh:
        pickle.dump(G, fh)
    on = sum(1 for *_, d in G.edges(data=True) if d["oid"])
    tr = sum(1 for *_, d in G.edges(data=True) if d["trail"])
    print(f"  graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges "
          f"({on} on program sidewalks, {tr} on groomed trails) in {time.time() - t0:.0f}s")
    return G


# ---- per-request scoring --------------------------------------------------
def edge_status(d, cond, passes, at):
    if d["oid"]:
        st = score.status(d["priority"], d["steep"], passes.get(d["oid"], {}).get("sidewalk"),
                          storm_end=cond["storm_end"], at=at, big_storm=cond["big_storm"])
        return "program" if st == "priority" else st
    if d["trail"]:
        return "groomed"
    if d.get("is_trail"):
        return "trail"
    return "unplanned"


def apply_costs(G, cond, at, avoid_steep=False, prefer_lit=False, hilly=False, trails=False, bare_trails=None):
    passes = plows.last_pass_per_segment(build_map.program_segments(), plows.read_log())
    storm = "storm" if cond["storm_end"] is not None else "calm"
    snow = snowy(cond, at, bare_trails)
    G.graph["snowy"] = snow
    for u, v, d in G.edges(data=True):
        st = edge_status(d, cond, passes, at)
        if st == "trail":
            # snow: ungroomed trail is snow-packed, rough and often remote. Bare: great running.
            c = UNPLANNED_COST[storm] * 2.5 if snow else 1.0
        else:
            c = COST.get(st, UNPLANNED_COST[storm])
        if trails and (st == "groomed" or (st == "trail" and not snow)):
            c *= TRAIL_MODE_DISCOUNT
        g = d.get("grade", 0.0)
        if avoid_steep:
            if d["steep"]:
                c *= 6.0  # > the 5x re-use penalty: re-running a street beats an icy hill
            c *= 1 + 40 * max(0.0, g - 0.03)  # 6% grade -> 2.2x, 10% -> 3.8x
        elif hilly and d["highway"] != "steps" and not (st == "trail" and snow):
            # hardest: climbing is *cheaper* (9% -> 0.4x) - never a discount onto
            # snowed-in backcountry trail
            c *= max(0.3, 1 - 8 * max(0.0, g - 0.015))
        elif d["steep"]:
            c *= 1.2
        if d["highway"] == "steps":
            c *= 4.0
        if prefer_lit and not d["lit"] and not d["oid"]:  # program streets are main roads: lit
            c *= 2.0
        d["status"], d["w"] = st, d["length"] * c


# ---- loops -----------------------------------------------------------------
MAX_SNAP_M = 300  # farthest a start may be from the walk network (landmarks are all < 160 m)


def nearest_node(G, lonlat):
    px, py = to_xy(*lonlat)
    best, bd = None, float("inf")
    for n, d in G.nodes(data=True):
        x, y = to_xy(*d["xy"])
        dd = (x - px) ** 2 + (y - py) ** 2
        if dd < bd:
            best, bd = n, dd
    return best, math.sqrt(bd)


def _bearing(a, b):
    ax, ay = to_xy(*a)
    bx, by = to_xy(*b)
    return (math.degrees(math.atan2(bx - ax, by - ay)) + 360) % 360


def _edge_coords(G, u, v):
    c = G.edges[u, v]["coords"]
    return c if c[0] == G.nodes[u]["xy"] else c[::-1]


def summarise(G, path):
    km_by, steep_m, lit_m, total = Counter(), 0.0, 0.0, 0.0
    climb, max_grade = 0.0, 0.0
    names, coords = [], [G.nodes[path[0]]["xy"]]
    for u, v in zip(path, path[1:]):
        d = G.edges[u, v]
        total += d["length"]
        km_by[d["status"]] += d["length"] / 1000
        steep_m += d["length"] if d["steep"] else 0
        lit_m += d["length"] if (d["lit"] or d["oid"]) else 0
        prof = d.get("ele_profile")
        if prof:
            if d["coords"][0] != G.nodes[u]["xy"]:  # running the edge backwards
                prof = prof[::-1]
            climb += sum(max(0.0, b - a) for a, b in zip(prof, prof[1:]))
            if d["length"] >= 40:
                max_grade = max(max_grade, d.get("grade", 0.0))
        label = d["name"] or (d["trail"] and f"{d['trail']} Trail") or ""
        if label and (not names or names[-1] != label):
            names.append(label)
        coords.extend(_edge_coords(G, u, v)[1:])
    good = sum(km_by[s] for s in (GOOD if G.graph.get("snowy", True) else GOOD | {"trail"}))
    return {
        "km": round(total / 1000, 2),
        "pct_cleared_or_groomed": round(100 * good / (total / 1000), 0) if total else 0,
        "trail_km": round(km_by["trail"] + km_by["groomed"], 2),
        "km_by_status": {k: round(v, 2) for k, v in km_by.most_common()},
        "steep_m": round(steep_m),
        "climb_m": round(climb),
        "max_grade_pct": round(100 * max_grade, 1),
        "pct_lit": round(100 * lit_m / total) if total else 0,
        "via": _dedupe_names(names),
        "coords": coords,
    }


def _dedupe_names(names, max_n=14):
    seen, out = set(), []
    for n in names:
        key = n.lower().replace("´", "'").replace("’", "'")
        if key not in seen:
            seen.add(key)
            out.append(n)
    return out[:max_n]


def write_gpx(coords, name, folder=ROUTES):
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
    path = folder / f"{safe}.gpx"
    pts = "\n".join(f'   <trkpt lat="{lat:.6f}" lon="{lon:.6f}"/>' for lon, lat in coords)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="winter-run-map" xmlns="http://www.topografix.com/GPX/1/1">\n'
        f' <trk><name>{name}</name><type>running</type><trkseg>\n{pts}\n </trkseg></trk>\n</gpx>\n',
        encoding="utf-8")
    return path


def plan_loop(G, start_lonlat, target_km, *, cond=None, at=None, avoid_steep=False,
              prefer_lit=False, hilly=False, trails=False, bare_trails=None, n=3, gpx=True):
    """Up to n candidate loops: out on the cheapest way, back a different way."""
    cond = cond or score.load_conditions()
    at = at or time.time()
    apply_costs(G, cond, at, avoid_steep and not hilly, prefer_lit, hilly, trails, bare_trails)
    src, snap_m = nearest_node(G, start_lonlat)
    if snap_m > MAX_SNAP_M:  # e.g. a tap on the harbour: don't silently start somewhere else
        raise ValueError(f"That start is {snap_m / 1000:.1f} km from the nearest street or path. "
                         "Put it on a street.")
    target = target_km * 1000
    dist, paths = nx.single_source_dijkstra(G, src, cutoff=target * 0.6 * 8, weight="w")

    # route length (metres) along each cheapest path
    length = {src: 0.0}
    for node in sorted(dist, key=dist.get):
        if node != src:
            p = paths[node]
            length[node] = length[p[-2]] + G.edges[p[-2], node]["length"]

    # turnaround candidates: best node per compass sector, at two radii
    origin = G.nodes[src]["xy"]
    best = {}
    for node, L in length.items():
        for frac in (0.42, 0.50):
            if abs(L - target * frac) > target * 0.05:
                continue
            sector = (int(_bearing(origin, G.nodes[node]["xy"]) // 45), frac)
            ratio = dist[node] / max(L, 1)  # avg cost multiplier along the way out
            q = ratio + abs(L - target * frac) / target
            if sector not in best or q < best[sector][0]:
                best[sector] = (q, node)

    loops = []
    for (sector, frac), (_, t) in sorted(best.items(), key=lambda kv: kv[1][0])[:16]:
        out = paths[t]
        out_edges = {frozenset(e) for e in zip(out, out[1:])}
        back = nx.dijkstra_path(G, t, src, weight=lambda u, v, d: d["w"] * (5 if frozenset((u, v)) in out_edges else 1))
        route = out + back[1:]
        s = summarise(G, route)
        s["_edges"] = {frozenset(e): G.edges[e]["length"] for e in zip(route, route[1:])}
        shared = sum(G.edges[u, v]["length"] for u, v in zip(back, back[1:]) if frozenset((u, v)) in out_edges)
        s["pct_out_and_back"] = round(100 * shared / max(1, s["km"] * 1000))
        s["direction"] = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][sector]
        # rank by what the router optimises: average cost per metre (status, steep, dark, rough trail)
        avg_cost = sum(G.edges[e]["w"] for e in zip(route, route[1:])) / max(1, s["km"] * 1000)
        hill_bonus = (s["climb_m"] / max(s["km"], 0.1)) / 40 if hilly else 0  # 40 m climb/km -> -1
        s["_score"] = (abs(s["km"] - target_km) / target_km * 3 + (avg_cost - 1) / 2 - hill_bonus
                       + s["pct_out_and_back"] / 200)
        loops.append(s)

    loops = [l for l in loops if abs(l["km"] - target_km) <= target_km * 0.25] or loops
    loops.sort(key=lambda l: l["_score"])
    def overlap(a, b):  # share of a's distance that b also covers
        return sum(m for e, m in a["_edges"].items() if e in b["_edges"]) / max(1, sum(a["_edges"].values()))

    picked = []
    for max_overlap in (0.6, 0.85, 1.01):  # prefer genuinely different routes, relax if there aren't enough
        for l in loops:
            if len(picked) == n:
                break
            if l not in picked and all(overlap(l, p) < max_overlap for p in picked):
                picked.append(l)
    if hilly:  # "hardest" means hardest: most climbing first
        picked.sort(key=lambda l: -l["climb_m"])
    else:
        picked.sort(key=lambda l: l["_score"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    for i, l in enumerate(picked):
        l["id"] = "ABCDEFG"[i]
        l.pop("_score")
        l.pop("_edges")
        if gpx:
            l["gpx"] = str(write_gpx(l["coords"], f"loop_{stamp}_{l['id']}_{l['km']:.1f}km"))
    return {"start_snapped_m": round(snap_m), "snow_on_trails": G.graph["snowy"], "loops": picked}
