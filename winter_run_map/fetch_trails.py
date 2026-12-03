"""Block 2: groomed winter trails from OpenStreetMap."""
import json
import re
import time

import requests

from . import config


def _overpass(q, attempts=4):
    """POST to Overpass, rotating mirrors and backing off on 429/5xx (it's often busy)."""
    last = None
    for i in range(attempts):
        url = config.OVERPASS_MIRRORS[i % len(config.OVERPASS_MIRRORS)]
        try:
            r = requests.post(url, data={"data": q},
                              headers={"User-Agent": config.USER_AGENT}, timeout=180)
            if r.status_code == 200:
                return r.json()["elements"]
            last = f"{url}: HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            last = f"{url}: {e}"
        print(f"    overpass busy ({last}), retrying...")
        time.sleep(10 * (i + 1))
    raise RuntimeError(f"Overpass failed after {attempts} tries: {last}")


def _way_feature(el, label, who):
    coords = [[round(p["lon"], 5), round(p["lat"], 5)] for p in el.get("geometry", [])]
    if len(coords) < 2:
        return None
    return {"type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"trail": label, "maintainer": who,
                           "osm_name": el.get("tags", {}).get("name", ""),
                           "surface": el.get("tags", {}).get("surface", ""),
                           "lit": el.get("tags", {}).get("lit", "")}}


def build_trail_features(named_ways, park_ways):
    """named_ways: OSM ways; park_ways: {park name: [OSM ways]} -> features."""
    feats, seen = [], set()
    for el in named_ways:
        name = el.get("tags", {}).get("name", "")
        for pat, (label, who) in config.GROOMED_TRAILS_BY_NAME.items():
            if re.search(pat, name):
                f = _way_feature(el, label, who)
                if f and el["id"] not in seen:
                    seen.add(el["id"]); feats.append(f)
                break
    for park, ways in park_ways.items():
        for el in ways:
            f = _way_feature(el, park, config.GROOMED_PARKS[park])
            if f and el["id"] not in seen:
                seen.add(el["id"]); feats.append(f)
    return feats


def fetch_all():
    s, w, n, e = config.BBOX
    bbox = f"{s},{w},{n},{e}"
    named = _overpass(f'[out:json][timeout:120];'
                      f'way["highway"~"footway|path|track|cycleway|pedestrian"]["name"]({bbox});'
                      f'out geom tags;')
    parks = {}
    for park in config.GROOMED_PARKS:
        parks[park] = _overpass(
            f'[out:json][timeout:120];'
            f'(way["leisure"="park"]["name"="{park}"]({bbox});'
            f' relation["leisure"="park"]["name"="{park}"]({bbox}););'
            f'map_to_area->.p;'
            f'way["highway"~"footway|path|track|pedestrian"](area.p);'
            f'out geom tags;')
    feats = build_trail_features(named, parks)
    config.RAW.mkdir(parents=True, exist_ok=True)
    path = config.RAW / "trails.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    by = {}
    for f in feats:
        by[f["properties"]["trail"]] = by.get(f["properties"]["trail"], 0) + 1
    print(f"  trails: {len(feats)} ways -> {path.relative_to(config.ROOT)}")
    for k, v in sorted(by.items()):
        print(f"     {k}: {v}")
    missing = ({l for l, _ in config.GROOMED_TRAILS_BY_NAME.values()} | set(config.GROOMED_PARKS)) - set(by)
    if missing:
        print(f"  ! not found in OSM: {', '.join(sorted(missing))}")
