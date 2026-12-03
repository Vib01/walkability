"""Winter Run Map, St. John's: one command to run each block.

Data
  python run.py fetch                    # City sidewalks + groomed trails + walk network (once a season)
  python run.py build --runs <folder>    # make the app page (add your TCX/GPX folder; stays private)
  python run.py publish                  # public map for GitHub Pages -> docs/index.html (never your runs)
  python run.py vercel                   # deploy the full app (planner + coach) to Vercel (never your runs)
  python run.py serve [--lan [--https]]  # THE APP: map + route planner + coach at http://localhost:8000
  python run.py log-plows [--every 120]  # leave running during a storm
  python run.py plow-types               # which vehicle types the City reports

Storm + routes
  python run.py storm-ended "2026-12-03 07:00" [--big]   # when the snow stopped ("none" to clear)
  python run.py set-home "47.57,-52.73"                  # your start point (stays on this computer)
  python run.py loop --start MUN --km 10 [--avoid-steep | --hilly] [--lit]   # 3 loops + GPX files
  python run.py coach ["10k from MUN, flat, it's dark"]  # FREE offline coach, no API key
  python run.py gemini ["10k from MUN, flat, it's dark"] # Gemini agent (free tier key: aistudio.google.com/apikey)
  python run.py ask ["10k from home, flat, it's dark"]   # Claude agent (free coach if no ANTHROPIC_API_KEY)
"""
import argparse
import json
import os
import sys

from winter_run_map import build_map, config, fetch_city, fetch_trails, plows, runs, score

COMMANDS = ["fetch", "fetch-trails", "fetch-walk", "build", "publish", "vercel", "all", "serve", "log-plows", "plow-types",
            "storm-ended", "set-home", "loop", "ask", "coach", "gemini"]


def _runs(folder):
    if not folder:
        return None
    feats, skipped = runs.load_runs(folder)
    w = sum(1 for f in feats if f["properties"]["season"] == "winter")
    print(f"  runs: {len(feats)} loaded ({w} winter), {skipped} skipped")
    fc = {"type": "FeatureCollection", "features": feats}
    (config.DATA / "runs.geojson").parent.mkdir(parents=True, exist_ok=True)
    (config.DATA / "runs.geojson").write_text(json.dumps(fc), encoding="utf-8")
    return fc


def _cached_runs():
    p = config.DATA / "runs.geojson"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def print_loops(res):
    print(f"Start: {res['start']} (snapped {res['start_snapped_m']} m to the network)")
    for l in res["loops"]:
        print(f"\n  Loop {l['id']}  {l['km']:.1f} km heading {l['direction']}  |  "
              f"{l['pct_cleared_or_groomed']:.0f}% cleared/groomed  |  climb {l.get('climb_m', 0)} m (max {l.get('max_grade_pct', 0)}%)  |  lit {l['pct_lit']}%")
        print("    " + ", ".join(f"{k} {v:.1f} km" for k, v in l["km_by_status"].items()))
        print("    via " + " â†’ ".join(l["via"]))
        print(f"    GPX: {l['gpx']}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap =argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=COMMANDS)
    ap.add_argument("text", nargs="*", help="time for storm-ended, lat,lon for set-home, question for ask")
    ap.add_argument("--runs", help="folder of .tcx/.gpx files (searched recursively)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="serve: also allow phones on your Wi-Fi")
    ap.add_argument("--https", action="store_true", help="serve: self-signed https, so phones allow 'My location'")
    ap.add_argument("--every", type=int, default=120, help="plow logging interval, seconds")
    ap.add_argument("--start", default="home")
    ap.add_argument("--km", type=float, default=10)
    ap.add_argument("--avoid-steep", action="store_true")
    ap.add_argument("--hilly", action="store_true", help="loop: hardest run, seek out climbing")
    ap.add_argument("--lit", action="store_true", help="prefer lit streets")
    ap.add_argument("--big", action="store_true", help="storm-ended: more than 25 cm fell")
    a = ap.parse_args(argv)
    text = " ".join(a.text).strip()

    if a.cmd in ("fetch", "all"):
        print("Fetching City sidewalk layers...")
        fetch_city.fetch_all()
    if a.cmd in ("fetch", "fetch-trails", "all"):
        print("Fetching groomed trails from OpenStreetMap...")
        fetch_trails.fetch_all()
    if a.cmd in ("fetch", "fetch-walk", "all"):
        from winter_run_map import loops
        print("Fetching the walking network from OpenStreetMap...")
        loops.fetch_walk()
        loops.load_graph(rebuild=True)
    if a.cmd in ("build", "all", "serve"):
        print("Building map...")
        build_map.build(_runs(a.runs) if a.runs else _cached_runs())
    if a.cmd == "publish":
        print("Building the public map (no runs, no home)...")
        build_map.build(None, out=config.PUBLIC_HTML, public=True, static=True)
        (config.PUBLIC_HTML.parent / ".nojekyll").write_text("")
        print("Commit docs/ and push; GitHub Pages serves it (Settings > Pages > main /docs).")
    if a.cmd == "vercel":
        from winter_run_map import deploy_vercel
        print("Deploying the full app to Vercel (no runs, no home, no keys)...")
        deploy_vercel.deploy()
    if a.cmd == "serve":
        from winter_run_map.server import serve
        serve(a.port, lan=a.lan, https=a.https)
    if a.cmd == "log-plows":
        plows.log_forever(a.every)
    if a.cmd == "plow-types":
        live = plows.snapshot()
        logged = plows.read_log()
        print(f"Live now: {len(live)} vehicles")
        for t, n in plows.vehicle_types(live + logged).most_common():
            tag = "sidewalk" if plows.is_sidewalk_machine(t) else "street"
            print(f"  {n:6d}  {t!r:40s} -> treated as {tag}")
    if a.cmd == "storm-ended":
        if not text:
            sys.exit('Give a time, e.g. python run.py storm-ended "2026-12-03 07:00"  (or "none")')
        c = score.save_conditions(None if text.lower() == "none" else text, a.big)
        print("Storm cleared." if c["storm_end"] is None else f"Snow stopped at {text}{' (>25 cm)' if a.big else ''}. Saved.")
    if a.cmd == "set-home":
        from winter_run_map import places
        if not places._latlon(text):
            sys.exit('Give coordinates, e.g. python run.py set-home "47.57,-52.73"')
        config.DATA.mkdir(parents=True, exist_ok=True)
        (config.DATA / "home.txt").write_text(text, encoding="utf-8")
        print("Home saved to data/home.txt")
    if a.cmd == "loop":
        from winter_run_map.tools import Toolbox
        print_loops(Toolbox().plan_loop(a.start, a.km, a.avoid_steep, a.lit, hilly=a.hilly))
    if a.cmd == "gemini":
        from winter_run_map.agent_gemini import chat_cli as gemini_chat
        gemini_chat(text or None)
    if a.cmd == "coach" or (a.cmd == "ask" and not os.environ.get("ANTHROPIC_API_KEY")):
        from winter_run_map.coach_free import chat_cli
        if a.cmd == "ask":
            print("(No ANTHROPIC_API_KEY set, using the free offline coach.)")
        chat_cli(text or None)
    elif a.cmd == "ask":
        from winter_run_map.agent import chat_cli
        chat_cli(text or None)


if __name__ == "__main__":
    sys.exit(main())
