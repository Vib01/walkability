"""All tunable settings in one place."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("WRM_DATA") or ROOT / "data")
# Hosted (Vercel): the data is a read-only snapshot - no GPX files, no saved settings, no graph rebuilds
READ_ONLY = bool(os.environ.get("WRM_READ_ONLY") or os.environ.get("VERCEL"))
RAW = DATA / "raw"
PLOW_LOG = DATA / "plow_log.jsonl"
OUT_HTML = DATA / "app" / "index.html"        # the app's page: private, may include your runs
PUBLIC_HTML = ROOT / "docs" / "index.html"     # GitHub Pages copy: map only, never your runs

# --- City of St. John's open ArcGIS server -------------------------------
CITY = "https://map.stjohns.ca/mapsrv/rest/services"
CITY_LAYERS = {
    # name -> layer URL
    "sidewalks": f"{CITY}/PublicWorks/Sidewalk_Route_Priority/MapServer/0",
    "school_zones": f"{CITY}/PublicWorks/Sidewalk_Route_Priority/MapServer/1",
}
PLOW_LAYER = f"{CITY}/AVL/MapServer/0"

# --- OpenStreetMap (Overpass) --------------------------------------------
OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
BBOX = (47.42, -52.85, 47.66, -52.62)  # south, west, north, east
USER_AGENT = "winter-run-map/0.1 (personal project)"

# Groomed / maintained winter trails (2025-26 season announcements).
# OSM trail name regex -> (label, who maintains it)
GROOMED_TRAILS_BY_NAME = {
    r"^Quidi Vidi Lake Trail$": ("Quidi Vidi Lake", "Grand Concourse + City"),
    r"^Mundy Pond Trail$": ("Mundy Pond", "Grand Concourse + City"),
    r"^Kenny.s Pond Trail$": ("Kenny's Pond", "City Parks"),
    r"^Waterford River Walk$": ("Waterford River T'Railway", "Grand Concourse"),
    r"^T.Railway": ("Waterford River T'Railway", "Grand Concourse"),
}
# Parks whose internal paths are groomed: OSM park name -> who maintains it
GROOMED_PARKS = {
    "Bannerman Park": "City Parks (loop)",
    "Bowring Park": "City Parks",
    "Bidgood Park": "Grand Concourse",
}

# --- Clearing estimates ---------------------------------------------------
# Hours after a storm ENDS until a sidewalk of this priority is *likely* clear.
# These are guesses. The City only commits to "most program sidewalks
# within 5 days". Tune them with your own plow logs.
CLEAR_HOURS = {"S": 12, "1A": 12, "1": 24, "2": 48, "3": 72, "4": 120}  # S = school zone
BIG_STORM_CM = 25          # above this, timelines get longer...
BIG_STORM_FACTOR = 1.5     # ...by this factor

# --- Plow matching --------------------------------------------------------
PLOW_MATCH_M = 30          # a ping within this many metres counts as a pass
PLOW_TRACK_MAX_GAP_M = 400 # join consecutive pings closer than this into a track
PLOW_TRACK_MAX_GAP_S = 600
# VehicleType substrings that mean "this machine clears sidewalks".
# Run `python run.py plow-types` during a storm and adjust.
SIDEWALK_VEHICLE_KEYWORDS = ["SIDEWALK", "TRACKLESS", "HOLDER", "PRINOTH", "BOBCAT"]

# --- Your runs ------------------------------------------------------------
WINTER_MONTHS = {12, 1, 2, 3}
RUN_SIMPLIFY_M = 15        # drop GPS points closer than this to the last kept one
