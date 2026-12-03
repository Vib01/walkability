"""Offline tests for Block 8 (loops) and Block 9 (agent). No network, no API key."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from winter_run_map import agent, loops, score

ROOT = Path(__file__).resolve().parent.parent
LON0, LAT0 = -52.72, 47.56
DLON, DLAT = 0.00266, 0.0018  # ~200 m grid spacing


def grid_walk(n=8):
    """An n x n street grid as OSM-style ways (rows and columns)."""
    nid = lambda i, j: 1000 + i * n + j
    pt = lambda i, j: {"lon": LON0 + j * DLON, "lat": LAT0 + i * DLAT}
    ways = []
    for i in range(n):
        ways.append({"id": i, "nodes": [nid(i, j) for j in range(n)], "geometry": [pt(i, j) for j in range(n)],
                     "tags": {"highway": "residential", "name": f"Row {i}"}})
        ways.append({"id": 100 + i, "nodes": [nid(j, i) for j in range(n)], "geometry": [pt(j, i) for j in range(n)],
                     "tags": {"highway": "residential", "name": f"Col {i}"}})
    return ways


# Row 0 is a priority-1 City sidewalk; column 0 is a steep priority-2 one.
PROGRAM = [
    {"type": "Feature", "properties": {"OBJECTID": 1, "Priority": "1", "Steep": "N"},
     "geometry": {"type": "LineString", "coordinates": [[LON0, LAT0], [LON0 + 7 * DLON, LAT0]]}},
    {"type": "Feature", "properties": {"OBJECTID": 2, "Priority": "2", "Steep": "Y"},
     "geometry": {"type": "LineString", "coordinates": [[LON0, LAT0], [LON0, LAT0 + 7 * DLAT]]}},
]


class Loops(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.G = loops.build_graph(grid_walk(), PROGRAM, [])

    def setUp(self):
        # plan_loop reads the plow log + City segments; point it at the fixture instead
        self._orig = (loops.build_map.program_segments, loops.plows.read_log)
        loops.build_map.program_segments = lambda: PROGRAM
        loops.plows.read_log = lambda: []

    def tearDown(self):
        loops.build_map.program_segments, loops.plows.read_log = self._orig

    def test_edges_matched_to_program(self):
        on = {d["oid"] for *_, d in self.G.edges(data=True) if d["oid"]}
        self.assertEqual(on, {1, 2})
        self.assertTrue(all(d["steep"] for *_, d in self.G.edges(data=True) if d["oid"] == 2))
        self.assertFalse(any(d["oid"] for u, v, d in self.G.edges(data=True) if d["name"] == "Row 3"))

    def test_loop_hits_target_and_returns_to_start(self):
        res = loops.plan_loop(self.G, (LON0, LAT0), 3, cond={"storm_end": None, "big_storm": False},
                              at=0, gpx=False)
        self.assertTrue(res["loops"])
        for l in res["loops"]:
            self.assertLessEqual(abs(l["km"] - 3) / 3, 0.25, l["km"])
            self.assertEqual(l["coords"][0], l["coords"][-1])  # a loop ends where it started

    def test_avoid_steep_skips_steep_column(self):
        cond = {"storm_end": None, "big_storm": False}
        res = loops.plan_loop(self.G, (LON0, LAT0), 2.4, cond=cond, at=0, avoid_steep=True, gpx=False)
        self.assertEqual(res["loops"][0]["steep_m"], 0)

    def test_gpx(self):
        with tempfile.TemporaryDirectory() as d:
            p = loops.write_gpx([(LON0, LAT0), (LON0 + DLON, LAT0)], "t 1", Path(d))
            self.assertIn('<trkpt lat="47.560000" lon="-52.720000"/>', p.read_text())


class ScoreParity(unittest.TestCase):
    """score.py and web/scoring.js must agree."""

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_python_matches_js(self):
        end = 1_800_000_000
        cases = []
        for pr in ("S", "1A", "1", "2", "3", "4"):
            for h in (-1, 3, 13, 30, 50, 80, 130):
                for big in (False, True):
                    for plow in (None, end + 600, end - 600):
                        cases.append({"pr": pr, "at": end + h * 3600, "big": big, "plow": plow})
        js = f"""
const {{ score }} = require({json.dumps(str(ROOT / 'winter_run_map' / 'web' / 'scoring.js'))});
const ch = {json.dumps(score.config.CLEAR_HOURS)};
const cases = {json.dumps(cases)};
console.log(JSON.stringify(cases.map(c => score({{Priority: c.pr, plow_sidewalk: c.plow}},
  {{stormEnd: {end} * 1000, at: c.at * 1000, bigStorm: c.big, clearHours: ch, bigFactor: {score.config.BIG_STORM_FACTOR}}}).status)));
"""
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
        py = [score.status(c["pr"], plow_sidewalk=c["plow"], storm_end=end, at=c["at"], big_storm=c["big"])
              for c in cases]
        self.assertEqual(py, json.loads(out))


# ---- agent loop with a scripted fake Claude ------------------------------------
def _resp(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks))


class FakeClient:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=lambda o: o.__dict__)))
        return self.script.pop(0)


class FakeTools:
    def __init__(self):
        self.seen = []

    def run(self, name, args):
        self.seen.append((name, args))
        if name == "plan_loop" and args["km"] > 42:
            raise ValueError("km must be between 2 and 42")
        return {"loops": [{"id": "A", "km": 10.1}]}


class Agent(unittest.TestCase):
    def test_tool_round_trip(self):
        client = FakeClient([
            _resp("tool_use", NS(type="text", text="Checking."),
                  NS(type="tool_use", id="t1", name="get_conditions", input={}),
                  NS(type="tool_use", id="t2", name="plan_loop", input={"start": "MUN", "km": 10})),
            _resp("end_turn", NS(type="text", text="Take loop A: 10.1 km.")),
        ])
        tools = FakeTools()
        coach = agent.RunCoach(client=client, toolbox=tools, verbose=False)
        self.assertEqual(coach.ask("10k from MUN"), "Take loop A: 10.1 km.")
        self.assertEqual([n for n, _ in tools.seen], ["get_conditions", "plan_loop"])
        # both results go back in ONE user message, matched by id
        results = client.calls[1]["messages"][-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])
        self.assertEqual(client.calls[0]["model"], agent.MODEL)
        self.assertEqual(client.calls[0]["fallbacks"], "default")

    def test_tool_error_is_reported_not_raised(self):
        client = FakeClient([
            _resp("tool_use", NS(type="tool_use", id="t1", name="plan_loop", input={"start": "MUN", "km": 100})),
            _resp("end_turn", NS(type="text", text="100 km is too far.")),
        ])
        coach = agent.RunCoach(client=client, toolbox=FakeTools(), verbose=False)
        self.assertEqual(coach.ask("100k"), "100 km is too far.")
        r = client.calls[1]["messages"][-1]["content"][0]
        self.assertTrue(r["is_error"])

    def test_refusal(self):
        coach = agent.RunCoach(client=FakeClient([_resp("refusal")]), toolbox=FakeTools(), verbose=False)
        self.assertIn("can't help", coach.ask("x"))

    def test_toolbox_rejects_unknown_tool_and_drops_extra_args(self):
        tb = agent.Toolbox()
        with self.assertRaises(ValueError):
            tb.run("delete_everything", {})
        self.assertEqual(tb.run("find_place", {"query": "47.57,-52.73", "junk": 1})["lat"], 47.57)

    def test_sun_times_plausible_for_december(self):
        from datetime import datetime
        rise, sett = agent.sun_times(datetime(2026, 12, 21))
        hours = (sett - rise).total_seconds() / 3600
        self.assertTrue(8.3 < hours < 9.0, hours)  # St. John's shortest day ~8.7 h


if __name__ == "__main__":
    unittest.main()


class FreeCoachParse(unittest.TestCase):
    def test_parse_requests(self):
        from datetime import datetime
        from winter_run_map.coach_free import parse
        now = datetime(2026, 12, 3, 9, 30)
        self.assertEqual(parse("10k from MUN, flat, it's dark", now),
                         {"km": 10, "start": "mun", "avoid_steep": True, "hilly": False, "prefer_lit": True})
        self.assertEqual(parse("half marathon from home", now)["km"], 21.1)
        self.assertAlmostEqual(parse("5 miles from quidi vidi", now)["km"], 8.045)
        self.assertEqual(parse("6 km starting at 10 Elizabeth Ave", now)["start"], "10 elizabeth ave")
        r = parse("8k from Bannerman Park, snow stopped at 7am", now)
        self.assertEqual((r["start"], r["storm_ended_at"]), ("bannerman park", "2026-12-03T07:00"))
        self.assertEqual(parse("snow stopped at 11pm, 5k from MUN", now)["storm_ended_at"], "2026-12-02T23:00")
        self.assertEqual(parse("12k from MUN tomorrow at 6", now)["run_at"], "2026-12-04T06:00")
        self.assertTrue(parse("blizzard, 5k from MUN", now)["big_storm"])
        self.assertEqual(parse("make it 6k", now), {"km": 6})


class Hills(unittest.TestCase):
    def setUp(self):
        self._orig = (loops.build_map.program_segments, loops.plows.read_log)
        loops.build_map.program_segments = lambda: PROGRAM
        loops.plows.read_log = lambda: []

    def tearDown(self):
        loops.build_map.program_segments, loops.plows.read_log = self._orig

    def _graph_with_hill(self):
        """Grid where column 7 (far east) is a 10% hill, everything else flat."""
        G = loops.build_graph(grid_walk(), PROGRAM, [])
        for u, v, d in G.edges(data=True):
            hill = d["name"] == "Col 7"
            n = len(loops._densify(d["coords"], 20))
            d["ele_profile"] = [i * d["length"] * 0.1 / max(n - 1, 1) for i in range(n)] if hill else [0.0] * n
            d["grade"] = 0.1 if hill else 0.0
        return G

    def test_hilly_seeks_climb_and_flat_avoids_it(self):
        G = self._graph_with_hill()
        cond = {"storm_end": None, "big_storm": False}
        start = (LON0 + 7 * DLON, LAT0)  # bottom of the hill
        hard = loops.plan_loop(G, start, 2.4, cond=cond, at=0, hilly=True, gpx=False)["loops"][0]
        flat = loops.plan_loop(G, start, 2.4, cond=cond, at=0, avoid_steep=True, gpx=False)["loops"][0]
        self.assertGreater(hard["climb_m"], flat["climb_m"])
        self.assertGreater(hard["climb_m"], 50)

    def test_climb_counts_direction(self):
        G = self._graph_with_hill()
        path = [1000 + i * 8 + 7 for i in range(4)]  # up column 7
        for u, v in zip(path, path[1:]):
            G.edges[u, v]["status"] = "unplanned"
        up = loops.summarise(G, path)["climb_m"]
        down = loops.summarise(G, path[::-1])["climb_m"]
        self.assertAlmostEqual(up, 60, delta=3)  # 3 x 200 m at 10%
        self.assertEqual(down, 0)


class Trails(unittest.TestCase):
    SUMMER = 1784000000  # 2026-07-13
    WINTER = 1768000000  # 2026-01-09

    def setUp(self):
        self._orig = (loops.build_map.program_segments, loops.plows.read_log)
        loops.build_map.program_segments = lambda: PROGRAM
        loops.plows.read_log = lambda: []
        walk = grid_walk()
        walk[2 * 4]["tags"] = {"highway": "path", "name": "River Trail", "surface": "gravel"}  # row 4 is a trail
        self.G = loops.build_graph(walk, PROGRAM, [])
        self.start = (LON0 + 3 * DLON, LAT0 + 4 * DLAT)  # on the trail

    def tearDown(self):
        loops.build_map.program_segments, loops.plows.read_log = self._orig

    def test_is_trail(self):
        self.assertTrue(loops.is_trail({"highway": "path"}))
        self.assertTrue(loops.is_trail({"highway": "footway", "name": "Rennie's River Trail"}))
        self.assertTrue(loops.is_trail({"highway": "footway", "surface": "gravel"}))
        self.assertFalse(loops.is_trail({"highway": "footway", "footway": "sidewalk", "name": "Some Trail"}))
        self.assertFalse(loops.is_trail({"highway": "footway"}))
        self.assertFalse(loops.is_trail({"highway": "residential", "name": "Trail Road"}))

    def test_season(self):
        calm = {"storm_end": None, "big_storm": False}
        self.assertTrue(loops.snowy(calm, self.WINTER))
        self.assertFalse(loops.snowy(calm, self.SUMMER))
        self.assertTrue(loops.snowy({"storm_end": self.SUMMER, "big_storm": False}, self.SUMMER))  # storm set
        self.assertFalse(loops.snowy(calm, self.WINTER, bare_trails=True))  # the runner knows best

    def test_trail_mode_uses_trails_only_when_bare(self):
        calm = {"storm_end": None, "big_storm": False}
        plan = lambda at, **kw: loops.plan_loop(self.G, self.start, 2.4, cond=calm, at=at, gpx=False, **kw)
        summer = plan(self.SUMMER, trails=True)
        winter = plan(self.WINTER, trails=True)
        bare = plan(self.WINTER, trails=True, bare_trails=True)
        self.assertFalse(summer["snow_on_trails"])
        self.assertTrue(winter["snow_on_trails"])
        self.assertGreater(summer["loops"][0]["trail_km"], 0.5)
        self.assertGreater(bare["loops"][0]["trail_km"], 0.5)
        self.assertLess(winter["loops"][0]["trail_km"], summer["loops"][0]["trail_km"])

    def test_trail_words(self):
        from winter_run_map.coach_free import parse
        self.assertTrue(parse("10k trail run from MUN")["trails"])
        r = parse("8k from Bannerman Park on trails, no snow")
        self.assertEqual((r["start"], r["trails"], r["bare_trails"]), ("bannerman park", True, True))
        self.assertEqual(parse("6k off-road from Signal Hill")["start"], "signal hill")
        self.assertNotIn("trails", parse("10k from MUN, flat"))


class Terrain(unittest.TestCase):
    def test_bilinear_sampling_and_bounds(self):
        import numpy as np
        from winter_run_map import elevation
        grid = np.array([[10, 20], [30, 40]], dtype="<f4")  # row 0 = north
        meta = {"west": 0.0, "east": 2.0, "south": 0.0, "north": 2.0}
        # pixel centres: (0.5,1.5)=10 (1.5,1.5)=20 (0.5,0.5)=30 (1.5,0.5)=40
        self.assertEqual(elevation.sample_grid(grid, meta, [(0.5, 1.5)])[0], 10.0)
        self.assertEqual(elevation.sample_grid(grid, meta, [(1.0, 1.0)])[0], 25.0)
        self.assertIsNone(elevation.sample_grid(grid, meta, [(5.0, 5.0)])[0])


class HillWords(unittest.TestCase):
    def test_parse(self):
        from winter_run_map.coach_free import parse
        self.assertEqual(parse("hardest 10k from MUN"), {"km": 10, "start": "mun", "hilly": True, "avoid_steep": False})
        r = parse("8k from downtown, avoid hills")
        self.assertEqual((r["start"], r["avoid_steep"], r["hilly"]), ("downtown", True, False))
        self.assertTrue(parse("hill workout from Signal Hill 6k")["hilly"])
