"""Block 6: bundle everything into one self-contained HTML map."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, plows
from .geo import line_length_m, lines_of, round_geom

WEB = Path(__file__).resolve().parent / "web"
KEEP_SIDEWALK = ("OBJECTID", "STREETNAME", "FROMSTREET", "TOSTREET", "Priority", "Steep", "SchoolZone")


def _load(name):
    p = config.RAW / f"{name}.geojson"
    if not p.exists():
        return {"type": "FeatureCollection", "features": []}
    return json.loads(p.read_text(encoding="utf-8"))


def program_segments():
    """All City program sidewalk segments (school-zone ones get Priority 'S')."""
    return _merge_program(_load("sidewalks"), _load("school_zones"))


def _merge_program(sidewalks, school_zones):
    feats = []
    for f in sidewalks["features"]:
        if f.get("geometry"):
            feats.append(f)
    for f in school_zones["features"]:  # extra school-zone sidewalks: cleared first
        if f.get("geometry"):
            p = dict(f["properties"])
            p["OBJECTID"] = f"S{p['OBJECTID']}"
            p["Priority"] = "S"
            feats.append({"type": "Feature", "geometry": f["geometry"], "properties": p})
    return feats


def prepare_sidewalks(sidewalks, school_zones, pings):
    feats = _merge_program(sidewalks, school_zones)
    passes = plows.last_pass_per_segment(feats, pings)
    out = []
    for f in feats:
        p = f["properties"]
        props = {k: p.get(k) for k in KEEP_SIDEWALK if p.get(k) not in (None, "", " ")}
        props["Priority"] = str(p.get("Priority") or "4").strip()
        props["len_m"] = round(sum(line_length_m(l) for l in lines_of(f["geometry"])))
        hit = passes.get(p["OBJECTID"], {})
        props["plow_sidewalk"] = hit.get("sidewalk")
        props["plow_street"] = hit.get("street")
        out.append({"type": "Feature", "geometry": round_geom(f["geometry"]), "properties": props})
    return {"type": "FeatureCollection", "features": out}, passes


def build(runs_fc=None, out=None, now=None):
    out = Path(out or config.OUT_HTML)
    now = now or time.time()
    pings = plows.read_log()
    sidewalks, passes = prepare_sidewalks(_load("sidewalks"), _load("school_zones"), pings)
    trails = _load("trails")
    trail_km = sum(line_length_m(l) for f in trails["features"] for l in lines_of(f["geometry"])) / 1000
    recent = [dict(p, sw=plows.is_sidewalk_machine(p["type"]))
              for p in pings if p["t"] >= now - 3 * 86400][-5000:]
    data = {
        "built": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
        "clearHours": config.CLEAR_HOURS, "bigFactor": config.BIG_STORM_FACTOR,
        "sidewalks": sidewalks, "trails": trails, "trailKm": trail_km,
        "runs": runs_fc or {"type": "FeatureCollection", "features": []},
        "recentPings": recent,
    }
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = (WEB / "template.html").read_text(encoding="utf-8")
    html = html.replace("/*__SCORING__*/", (WEB / "scoring.js").read_text(encoding="utf-8"))
    assert "/*__DATA__*/null" in html, "data placeholder missing from template.html"
    html = html.replace("/*__DATA__*/null", blob)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    n_sw = sum(1 for v in passes.values() if "sidewalk" in v)
    print(f"  map: {len(sidewalks['features'])} sidewalk segments, {len(trails['features'])} trail ways "
          f"({trail_km:.1f} km), {len(data['runs']['features'])} runs, {len(pings)} plow pings "
          f"({n_sw} segments with a sidewalk-plow pass)")
    print(f"  -> {out}  ({out.stat().st_size / 1e6:.1f} MB)")
    return out
