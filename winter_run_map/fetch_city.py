"""Block 1: download the City's sidewalk clearing layers as GeoJSON."""
import json

import requests

from . import config


def query_layer(layer_url, where="1=1", page=1000, session=None):
    """Download every feature of an ArcGIS layer as one GeoJSON FeatureCollection."""
    s = session or requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    feats, offset = [], 0
    while True:
        r = s.get(f"{layer_url}/query", params={
            "where": where, "outFields": "*", "outSR": 4326, "f": "geojson",
            "resultOffset": offset, "resultRecordCount": page, "orderByFields": "OBJECTID",
        }, timeout=60)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"{layer_url}: {data['error']}")
        batch = data.get("features", [])
        feats.extend(batch)
        if len(batch) < page and not data.get("exceededTransferLimit"):
            break
        offset += len(batch)
        if not batch:
            break
    return {"type": "FeatureCollection", "features": feats}


def fetch_all():
    config.RAW.mkdir(parents=True, exist_ok=True)
    for name, url in config.CITY_LAYERS.items():
        fc = query_layer(url)
        path = config.RAW / f"{name}.geojson"
        path.write_text(json.dumps(fc), encoding="utf-8")
        print(f"  {name}: {len(fc['features'])} features -> {path.relative_to(config.ROOT)}")
