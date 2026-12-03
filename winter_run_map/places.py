"""Turn 'MUN', 'home', '10 Elizabeth Ave' or '47.57,-52.73' into (lon, lat)."""
import os
import re

import requests

from . import config

GEOCODER = f"{config.CITY}/CSJ_Locators/CSJ_COMPOSITE/GeocodeServer/findAddressCandidates"

# Landmarks the City's address locator doesn't know (checked against OSM, Dec 2026).
LANDMARKS = {
    "mun": ("Memorial University (St. John's campus)", -52.73519, 47.57328),
    "memorial university": ("Memorial University (St. John's campus)", -52.73519, 47.57328),
    "signal hill": ("Signal Hill", -52.68037, 47.57213),
    "avalon mall": ("Avalon Mall", -52.75394, 47.56136),
    "bannerman park": ("Bannerman Park", -52.70834, 47.57134),
    "quidi vidi lake": ("Quidi Vidi Lake", -52.68936, 47.58124),
    "quidi vidi": ("Quidi Vidi Lake", -52.68936, 47.58124),
    "kenny's pond": ("Kenny's Pond", -52.71553, 47.59058),
    "kennys pond": ("Kenny's Pond", -52.71553, 47.59058),
    "mundy pond": ("Mundy Pond", -52.74702, 47.54906),
    "bowring park": ("Bowring Park", -52.75477, 47.52212),
    "long pond": ("Long Pond", -52.73353, 47.57787),
    "the rooms": ("The Rooms", -52.71149, 47.56610),
    "confederation building": ("Confederation Building", -52.72601, 47.58220),
    "downtown": ("Downtown (Water St)", -52.70800, 47.56400),
}


def home():
    """Your start point, from WRM_HOME='lat,lon' or data/home.txt (kept out of the code)."""
    raw = os.environ.get("WRM_HOME")
    p = config.DATA / "home.txt"
    if not raw and p.exists():
        raw = p.read_text(encoding="utf-8").strip()
    return _latlon(raw) if raw else None


def _latlon(s):
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", s or "")
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    lat, lon = (a, b) if abs(a) < abs(b) else (b, a)  # St. John's: |lat| 47 < |lon| 52
    return lon, lat


def resolve(text):
    """-> (label, lon, lat). Raises ValueError if it can't be found."""
    t = (text or "").strip()
    key = t.lower().rstrip(".")
    if key in ("home", "my house", "my place", "house"):
        h = home()
        if not h:
            raise ValueError("No home set. Run: python run.py set-home \"47.57,-52.73\"")
        return ("home", *h)
    ll = _latlon(t)
    if ll:
        return (t, *ll)
    for k, v in LANDMARKS.items():
        if key == k or key.replace("the ", "") == k or key == v[0].lower():
            return v
    r = requests.get(GEOCODER, params={"SingleLine": t, "outSR": 4326, "maxLocations": 1, "f": "json"},
                     headers={"User-Agent": config.USER_AGENT}, timeout=20)
    r.raise_for_status()
    c = r.json().get("candidates", [])
    if c and c[0].get("score", 0) >= 80:
        return (c[0]["address"].title(), c[0]["location"]["x"], c[0]["location"]["y"])
    for k, v in LANDMARKS.items():  # loose match last: "near MUN", "quidi vidi boathouse"
        if k in key:
            return v
    raise ValueError(f"Couldn't find '{t}'. Try a street address or 'lat,lon'.")
