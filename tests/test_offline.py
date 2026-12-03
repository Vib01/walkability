"""Offline tests: no network. Run with  python -m unittest discover tests"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from winter_run_map import build_map, config, plows, runs

ROOT = Path(__file__).resolve().parent.parent

# A sidewalk running east-west along lat 47.56 for ~300 m, and a far-away one.
SEG = {"type": "Feature", "properties": {"OBJECTID": 1, "Priority": "2", "Steep": "Y", "STREETNAME": "TEST ST"},
       "geometry": {"type": "LineString", "coordinates": [[-52.7100, 47.5600], [-52.7060, 47.5600]]}}
FAR = {"type": "Feature", "properties": {"OBJECTID": 2, "Priority": "1", "Steep": "N"},
       "geometry": {"type": "LineString", "coordinates": [[-52.6500, 47.6000], [-52.6490, 47.6000]]}}


def ping(t, lon, lat, vtype="SIDEWALK PLOW", vehicle="SW1"):
    return {"vehicle": vehicle, "type": vtype, "t": t, "lon": lon, "lat": lat, "driving": "yes"}


class PlowMatch(unittest.TestCase):
    def test_ping_on_segment_counts_as_sidewalk_pass(self):
        r = plows.last_pass_per_segment([SEG, FAR], [ping(1000, -52.7080, 47.56005)])  # ~6 m off
        self.assertEqual(r, {1: {"sidewalk": 1000}})

    def test_far_ping_ignored(self):
        r = plows.last_pass_per_segment([SEG], [ping(1000, -52.7080, 47.5610)])  # ~110 m off
        self.assertEqual(r, {})

    def test_street_plow_kept_separate_and_latest_wins(self):
        ps = [ping(1000, -52.7080, 47.5600, "TA PLOW TRUCK", "T1"),
              ping(2000, -52.7070, 47.5600, "TA PLOW TRUCK", "T1"),
              ping(1500, -52.7090, 47.5600)]
        r = plows.last_pass_per_segment([SEG], ps)
        self.assertEqual(r[1], {"street": 2000, "sidewalk": 1500})

    def test_short_hop_between_pings_covers_segment(self):
        # two pings 30 m north/south of the far segment's ends, hop runs along it
        ps = [ping(1000, -52.6505, 47.60003), ping(1100, -52.6485, 47.60003)]
        self.assertIn(2, plows.last_pass_per_segment([FAR], ps))

    def test_log_dedupes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            self.assertEqual(len(plows.append_new([ping(1, 0, 0)], p)), 1)
            self.assertEqual(len(plows.append_new([ping(1, 0, 0), ping(2, 0, 0)], p)), 1)
            self.assertEqual(len(plows.read_log(p)), 2)


class Runs(unittest.TestCase):
    def test_tcx_and_gpx(self):
        tcx = """<?xml version="1.0"?><TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
<Activities><Activity Sport="Running"><Id>2025-01-15T11:00:00Z</Id><Lap StartTime="2025-01-15T11:00:00Z"><Track>
<Trackpoint><Position><LatitudeDegrees>47.56</LatitudeDegrees><LongitudeDegrees>-52.71</LongitudeDegrees></Position></Trackpoint>
<Trackpoint><Position><LatitudeDegrees>47.57</LatitudeDegrees><LongitudeDegrees>-52.71</LongitudeDegrees></Position></Trackpoint>
</Track></Lap></Activity></Activities></TrainingCenterDatabase>"""
        gpx = """<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
<trkpt lat="47.56" lon="-52.71"><time>2025-07-01T10:00:00Z</time></trkpt>
<trkpt lat="47.56" lon="-52.70"><time>2025-07-01T10:05:00Z</time></trkpt></trkseg></trk></gpx>"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.tcx").write_text(tcx)
            (Path(d) / "sub").mkdir()
            (Path(d) / "sub" / "b.gpx").write_text(gpx)
            (Path(d) / "broken.gpx").write_text("<gpx")
            feats, skipped = runs.load_runs(d)
        by = {f["properties"]["file"]: f["properties"] for f in feats}
        self.assertEqual(skipped, 1)
        self.assertEqual(by["a.tcx"]["season"], "winter")
        self.assertAlmostEqual(by["a.tcx"]["km"], 1.11, places=1)
        self.assertEqual(by["b.gpx"]["season"], "other")


class Build(unittest.TestCase):
    def test_build_writes_html_with_plow_pass(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            old = (config.RAW, config.PLOW_LOG)
            config.RAW, config.PLOW_LOG = d / "raw", d / "log.jsonl"
            try:
                config.RAW.mkdir()
                (config.RAW / "sidewalks.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [SEG, FAR]}))
                plows.append_new([ping(5000, -52.7080, 47.5600)])
                out = build_map.build(out=d / "index.html", now=6000)
                html = out.read_text(encoding="utf-8")
            finally:
                config.RAW, config.PLOW_LOG = old
        self.assertNotIn("/*__DATA__*/", html)
        self.assertNotIn("/*__SCORING__*/", html)
        self.assertIn('"plow_sidewalk":5000', html)
        self.assertIn("TEST ST", html)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Scoring(unittest.TestCase):
    def test_js_scoring(self):
        r = subprocess.run(["node", str(ROOT / "tests" / "scoring.test.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
