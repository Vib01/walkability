"""Deploy the full app (map + route planner + coach) to Vercel.

    python run.py vercel            # assemble data/deploy/winter-run-map and deploy to production

What goes up (and nothing else):
    public/        the page (no runs, no home) + PWA files, served by Vercel's CDN
    api/index.py   one Python function that runs winter_run_map.server's request handler
    winter_run_map/ the code
    wrm_data/      a read-only snapshot of public data: the route graph and City/OSM layers

Your runs, home location, API keys and certificates are never copied. The coach is the free
offline one unless you add a Gemini key to the Vercel project yourself:
    vercel env add GEMINI_API_KEY production      (run inside data/deploy/winter-run-map)
"""
import json
import shutil
import subprocess

from . import build_map, config, loops

DEPLOY = config.DATA / "deploy" / "winter-run-map"  # folder name = Vercel project name
REQUIREMENTS = """networkx==3.6.1
requests>=2.31
google-genai>=1.0
"""
ENTRY = '''"""Vercel entry point: the same request handler as `python run.py serve`."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("WRM_DATA", os.path.join(ROOT, "wrm_data"))
os.environ.setdefault("WRM_READ_ONLY", "1")
# Vercel runs on UTC; the app's "snow stopped at 7", "tomorrow at 6" and daylight are St. John's time.
# POSIX rule (no tz database needed): UTC-3:30, daylight time from the 2nd Sunday of March to the 1st of November.
os.environ["TZ"] = "NST3:30NDT,M3.2.0,M11.1.0"
time.tzset()

from winter_run_map.server import Handler  # noqa: E402


class handler(Handler):  # Vercel looks for a BaseHTTPRequestHandler subclass named "handler"
    pass
'''
VERCEL_JSON = {
    "framework": None,
    "outputDirectory": "public",
    "functions": {"api/index.py": {"maxDuration": 60, "includeFiles": "{winter_run_map,wrm_data}/**"}},
    "rewrites": [{"source": "/api/:path*", "destination": "/api/index"}],
    "headers": [
        {"source": "/sw.js", "headers": [{"key": "Cache-Control", "value": "no-cache"}]},
        {"source": "/manifest.webmanifest", "headers": [{"key": "Content-Type", "value": "application/manifest+json"}]},
    ],
}
DATA_FILES = ["walk_graph.pkl", "raw/sidewalks.geojson", "raw/school_zones.geojson", "raw/trails.geojson",
              "plow_log.jsonl"]  # plow GPS is the City's public data


def assemble():
    if not loops.GRAPH_PKL.exists():
        raise SystemExit("No route graph yet: run `python run.py fetch` first.")
    loops.load_graph()  # make sure the saved graph is current before shipping it
    for sub in ("public", "api", "winter_run_map", "wrm_data"):  # keep .vercel (the project link)
        shutil.rmtree(DEPLOY / sub, ignore_errors=True)
    DEPLOY.mkdir(parents=True, exist_ok=True)

    build_map.build(None, out=DEPLOY / "public" / "index.html", public=True, static=False)
    shutil.copytree(config.ROOT / "winter_run_map", DEPLOY / "winter_run_map",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "web"))
    for rel in DATA_FILES:
        src = config.DATA / rel
        if src.exists():
            (DEPLOY / "wrm_data" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, DEPLOY / "wrm_data" / rel)
    (DEPLOY / "api").mkdir()
    (DEPLOY / "api" / "index.py").write_text(ENTRY, encoding="utf-8")
    (DEPLOY / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (DEPLOY / "vercel.json").write_text(json.dumps(VERCEL_JSON, indent=2), encoding="utf-8")
    (DEPLOY / ".vercelignore").write_text("__pycache__\n*.pyc\n", encoding="utf-8")

    # belt and braces: nothing private in the bundle
    leaks = [p for p in DEPLOY.rglob("*") if p.is_file() and (
        p.name in ("home.txt", "runs.geojson", "conditions.json", "gemini_model.txt") or p.suffix in (".pem", ".env"))]
    if leaks:
        raise SystemExit(f"Refusing to deploy private files: {leaks}")
    size = sum(p.stat().st_size for p in DEPLOY.rglob("*") if p.is_file() and ".vercel" not in p.parts)
    print(f"  assembled {DEPLOY.relative_to(config.ROOT)} ({size / 1e6:.1f} MB)")
    return DEPLOY


def deploy(prod=True):
    folder = assemble()
    vercel = shutil.which("vercel") or shutil.which("vercel.cmd")
    if not vercel:
        raise SystemExit("Vercel CLI not found: npm i -g vercel, then `vercel login`.")
    cmd = [vercel, "deploy", "--yes"] + (["--prod"] if prod else [])
    print("  " + " ".join(cmd[1:]) + "  (in " + str(folder.relative_to(config.ROOT)) + ")")
    subprocess.run(cmd, cwd=folder, check=True)
