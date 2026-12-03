"""Shared by every route agent (Claude, Gemini, free coach): prompt, tool schemas, tool code.

The rule: the model never draws a route. It can only call these tools and
describe loops that plan_loop actually returned.
"""
import copy
import math
import threading
import time
from datetime import datetime, timezone

from . import build_map, config, loops, places, plows, score
from .geo import line_length_m, lines_of

_GRAPH_LOCK = threading.RLock()
_SHARED_G = None  # one walk graph per process, shared by every session

SYSTEM = """You help one runner pick winter running routes in St. John's, Newfoundland.

How to work:
- Call get_conditions first in a conversation, so you know the time, daylight and snow-clearing state.
- To suggest a route, call plan_loop. Only recommend loops that plan_loop returned, using its numbers
  (km, % cleared, climb_m, steep metres, % lit, streets in "via"). Never invent streets, distances or loops,
  and never describe turn-by-turn directions beyond the "via" list.
- If the runner gives a start you aren't sure of, call find_place first. If they say "home" and it
  isn't set, tell them how to set it (python run.py set-home "lat,lon").
- If they tell you when the snow stopped, pass it as storm_ended_at (local time, "YYYY-MM-DDTHH:MM").
- Translate their words into parameters: "flat"/"icy"/"avoid hills" -> avoid_steep=true;
  "hardest"/"hilly"/"hill workout"/"max climbing"/"make it hurt" -> hilly=true;
  "dark"/"early"/"evening" or get_conditions says it's dark -> prefer_lit=true;
  "trail"/"trails"/"off-road"/"dirt"/"East Coast Trail" -> trails=true;
  "no snow"/"trails are bare"/"dry trails" -> bare_trails=true.
- Trails: when snow_on_trails is true, only groomed trails are safe; ungroomed "trail" km are
  snow-covered, so name them as a risk. When it's false, trails are good running - say so.
- For hilly runs, if get_conditions shows a storm ended recently, warn plainly that steep sidewalks
  are the iciest ones. If no storm is set, don't call it a post-storm run.

How to answer:
- Recommend one loop, say why in a sentence or two, and give its GPX path (if there's no "gpx" field,
  say "tap Download GPX on the route card"). Mention the runner-up briefly.
- Be plain about risk: name any steep, not-yet-cleared ("not_yet", "progress") or "unplanned" km
  (streets outside the City's sidewalk program, which are often snow-covered after a storm).
- Clearing status is an estimate from the City's priority list unless it says "plowed" (GPS-confirmed).
  Say so when the estimate is doing the work.
- Keep it short: a runner reads this on a phone before heading out."""

TOOLS = [
    {
        "name": "get_conditions",
        "description": ("Current local time, daylight (sunrise/sunset), and snow-clearing summary for "
                        "St. John's: hours since the snow stopped, km of City program sidewalk by "
                        "status, km of groomed trail, and how fresh the plow GPS log is."),
        "input_schema": {
            "type": "object",
            "properties": {
                "storm_ended_at": {"type": "string",
                                   "description": "Override: when the snow stopped, local 'YYYY-MM-DDTHH:MM'."},
                "big_storm": {"type": "boolean", "description": "True if more than 25 cm fell."},
            },
        },
    },
    {
        "name": "find_place",
        "description": ("Resolve a start point (landmark like 'MUN' or 'Quidi Vidi', a street address, "
                        "'home', or 'lat,lon') to coordinates. Use it to check a start before planning."),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "plan_loop",
        "description": ("Plan up to 3 candidate running loops on the real street/trail network, routed to "
                        "prefer cleared sidewalks and groomed trails. Each loop has km, "
                        "pct_cleared_or_groomed, km_by_status, climb_m (total ascent), max_grade_pct, steep_m, pct_lit, via (street/trail names "
                        "in order), trail_km, direction, and a GPX file path for the watch. "
                        "snow_on_trails says whether ungroomed trails were treated as snowy."),
        "input_schema": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "Landmark, address, 'home', or 'lat,lon'."},
                "km": {"type": "number", "description": "Target distance in km (2-42)."},
                "avoid_steep": {"type": "boolean", "description": "Avoid hills: penalise steep grades and City-flagged steep streets."},
                "hilly": {"type": "boolean", "description": "Hardest run: seek out as much climbing as possible (hill training)."},
                "prefer_lit": {"type": "boolean", "description": "Prefer lit streets/paths (dark runs)."},
                "trails": {"type": "boolean", "description": ("Trail run: seek out paths and trails (Grand Concourse walkways, "
                           "river trails, East Coast Trail). With snow on the ground only groomed trails count.")},
                "bare_trails": {"type": "boolean", "description": "The runner says the trails have no snow (overrides the season)."},
                "run_at": {"type": "string", "description": "When they'll run, local 'YYYY-MM-DDTHH:MM'. Default now."},
                "storm_ended_at": {"type": "string", "description": "When the snow stopped, if the runner said so."},
                "big_storm": {"type": "boolean"},
            },
            "required": ["start", "km"],
        },
    },
]


# ---- tool implementations ---------------------------------------------------
def _ts(s):
    return datetime.fromisoformat(s).timestamp() if s else None


def sun_times(day, lat=47.5615, lon=-52.7126):
    """Approximate sunrise/sunset (local clock time of this computer) - NOAA simple formula."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(decl))
                                - math.tan(math.radians(lat)) * math.tan(decl)))
    utc_midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()
    rise = utc_midnight + (720 - 4 * (lon + ha) - eqt) * 60   # NOAA: minutes after UTC midnight
    sett = utc_midnight + (720 - 4 * (lon - ha) - eqt) * 60
    return datetime.fromtimestamp(rise), datetime.fromtimestamp(sett)  # naive local times


class Toolbox:
    def __init__(self):
        self.last_loops = []
        self.last_plan = None
        self.storm_default = None  # (storm_ended_at, big_storm) from the browser; else the saved setting

    @property
    def G(self):
        global _SHARED_G
        with _GRAPH_LOCK:
            if _SHARED_G is None:
                _SHARED_G = loops.load_graph()
        return _SHARED_G

    def _cond(self, storm_ended_at=None, big_storm=None):
        c = score.load_conditions()
        if self.storm_default is not None:
            se, big = self.storm_default
            c = {"storm_end": _ts(se), "big_storm": bool(big)}
        if storm_ended_at:
            c = {"storm_end": _ts(storm_ended_at), "big_storm": c["big_storm"]}
        if big_storm is not None:
            c["big_storm"] = bool(big_storm)
        return c

    def get_conditions(self, storm_ended_at=None, big_storm=None):
        now = time.time()
        c = self._cond(storm_ended_at, big_storm)
        rise, sett = sun_times(datetime.now())
        nowdt = datetime.now()
        out = {
            "now_local": nowdt.strftime("%a %Y-%m-%d %H:%M"),
            "sunrise": rise.strftime("%H:%M"), "sunset": sett.strftime("%H:%M"),
            "is_dark_now": not (rise <= nowdt <= sett),
            "snow_on_trails_assumed": loops.snowy(c, now),
            "clearing_hours_by_priority_estimate": config.CLEAR_HOURS,
        }
        segs = build_map.program_segments()
        passes = plows.last_pass_per_segment(segs, plows.read_log())
        km = {}
        for f in segs:
            p = f["properties"]
            st = score.status(p.get("Priority"), p.get("Steep") == "Y",
                              passes.get(p["OBJECTID"], {}).get("sidewalk"),
                              storm_end=c["storm_end"], at=now, big_storm=c["big_storm"])
            label = f"priority_{p.get('Priority')}" if st == "priority" else st
            km[label] = km.get(label, 0) + sum(line_length_m(l) for l in lines_of(f["geometry"])) / 1000
        out["program_sidewalk_km_by_status"] = {k: round(v, 1) for k, v in sorted(km.items())}
        if c["storm_end"] is None:
            out["storm"] = "No storm set: statuses show City clearing priority only."
        else:
            out["storm_ended_local"] = datetime.fromtimestamp(c["storm_end"]).strftime("%a %H:%M")
            out["hours_since_snow_stopped"] = round((now - c["storm_end"]) / 3600, 1)
            out["big_storm_over_25cm"] = c["big_storm"]
        trails = build_map._load("trails")["features"]
        out["groomed_trail_km"] = round(sum(line_length_m(l) for f in trails for l in lines_of(f["geometry"])) / 1000, 1)
        log = plows.read_log()
        out["plow_gps_log"] = ({"pings": len(log), "latest_local": datetime.fromtimestamp(max(p["t"] for p in log)).strftime("%a %H:%M")}
                               if log else "empty: no plow GPS confirmation available, statuses are estimates")
        return out

    def find_place(self, query):
        label, lon, lat = places.resolve(query)
        return {"label": label, "lat": round(lat, 5), "lon": round(lon, 5)}

    def plan_loop(self, start, km, avoid_steep=False, prefer_lit=False, run_at=None,
                  storm_ended_at=None, big_storm=None, hilly=False, trails=False, bare_trails=None):
        km = float(km)
        if not 2 <= km <= 42:
            raise ValueError("km must be between 2 and 42")
        label, lon, lat = places.resolve(start)
        s, w, n, e = loops.WALK_BBOX
        if not (s <= lat <= n and w <= lon <= e):
            raise ValueError(f"'{label}' is outside the St. John's area this map covers. Pick a start in the city.")
        with _GRAPH_LOCK:  # costs are written onto the shared graph
            res = loops.plan_loop(self.G, (lon, lat), km, cond=self._cond(storm_ended_at, big_storm),
                                  at=_ts(run_at) or time.time(), avoid_steep=bool(avoid_steep),
                                  prefer_lit=bool(prefer_lit), hilly=bool(hilly), trails=bool(trails),
                                  bare_trails=None if bare_trails is None else bool(bare_trails),
                                  gpx=not config.READ_ONLY)  # hosted: the browser makes the GPX
        # full version (with geometry) for the map UI...
        self.last_plan = {"start": label, "start_lonlat": [lon, lat], **copy.deepcopy(res)}
        self.last_loops = self.last_plan["loops"]
        # ...stripped version for the model: it can't misuse geometry it never sees
        for l in res["loops"]:
            l.pop("coords", None)
        return {"start": label, **res}

    def run(self, name, args):
        if name not in ("get_conditions", "find_place", "plan_loop"):
            raise ValueError(f"unknown tool {name}")
        allowed = set(next(t for t in TOOLS if t["name"] == name)["input_schema"]["properties"])
        return getattr(self, name)(**{k: v for k, v in (args or {}).items() if k in allowed})
