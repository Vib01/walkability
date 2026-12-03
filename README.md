# Winter Run Map, St. John's

Shows which sidewalks and trails are likely runnable after a snowstorm. It combines:

| Layer | Source |
|---|---|
| Sidewalk clearing priority (1A, 1–4) and steep flag | City of St. John's open map server, `PublicWorks/Sidewalk_Route_Priority` (1,349 segments, plus 43 school-zone segments) |
| Live plow GPS | City AVL layer `AVL/MapServer/0` (where each vehicle is *now*) |
| Groomed winter trails | OpenStreetMap paths: Quidi Vidi Lake, Mundy Pond, Kenny's Pond, Waterford River / T'Railway, plus the paths inside Bannerman, Bowring and Bidgood parks |
| Your runs | Any folder of `.tcx` / `.gpx` files, split into winter (Dec–Mar) and other |
| Elevation | City 3 m terrain model `Mapcentre/DEM_2013`, downloaded once as a grid and checked against the City's own point samples |

## Quick start: the app

```
pip install requests lxml networkx numpy google-genai
python run.py fetch                       # once a season: City data, trails, walk network
$env:GEMINI_API_KEY="your-key"            # optional: free key at aistudio.google.com/apikey
python run.py serve                       # opens http://localhost:8000
```
The app has three tabs:
- **Plan a run:** pick a start (landmark, typed address, your location, or home), drag the distance slider, and choose a route style: **Flat & safe**, **Balanced**, or **Hardest** (maximum climbing). Tap **Find routes**. You get three loops on the map, each with km, climb, % cleared, % lit, the streets it uses, and **GPX for your watch**.
- **Ask coach:** plain-English chat ("hardest 8k from downtown", "make it 6k"). It uses Gemini if `GEMINI_API_KEY` was set when you started the app, and the free offline coach otherwise. Either way, its routes are drawn on the map.
- **Conditions:** when the snow stopped, and the cleared-sidewalk colours. The storm time you set here is used by the planner and the coach too.

To use it on your phone over the same Wi-Fi, run `python run.py serve --lan --https` and open the address it prints. The phone warns once that the certificate isn't trusted (it was made on your computer, in `data/`); tap Advanced, then Proceed. HTTPS is needed because browsers only share your location with secure pages.

**Start point:** "My location" tries GPS first, then a coarser Wi-Fi fix, and falls back to where you were in the last 30 minutes. If location is blocked or unavailable, it tells you why (permission, Windows location setting, timeout). It always shows a blue pin you can drag. Tapping the map sets the start anywhere, with no location permission needed.

To keep your Gemini key across sessions, run `setx GEMINI_API_KEY "your-key"` once, then open a new terminal.

In the map:
- **Snow stopped at** — when the storm ended. Leave it blank to see the clearing priorities.
- **I want to run at** — now, or e.g. tomorrow at 6 am, to plan ahead.
- Colours: dark green = a sidewalk plow's GPS passed after the snow stopped; green = likely clear; amber = in progress; red = not yet; grey = storm ongoing. A dotted line means steep, so expect ice.

## Trails

Tick **Trails** (or say "trail run" to the coach) and routes go looking for paths: the Grand Concourse walkways, Rennie's River, Long Pond and the Pippy Park trails, the Waterford River Walk and T'Railway, North Head and the East Coast Trail. About 300 km of trail from OpenStreetMap. The **All trails** map layer shows them.

Snow decides what counts. From December to March, or whenever a storm is set, only **groomed** trails get the trail bonus, and any ungroomed trail on a route is flagged "likely snowy". If the ground is actually bare, tick **Trails are bare** (or tell the coach "no snow"). From April to November every trail counts.

## The full app online (Vercel)

https://winter-run-map.vercel.app has everything: the map, route planning (including trails and hardest), the coach, and GPX downloads. Deploy updates with:
```
python run.py vercel        # needs the Vercel CLI, logged in (npm i -g vercel; vercel login)
```
This assembles `data/deploy/winter-run-map/` and deploys it. The bundle contains the code, the page, and a read-only snapshot of public data (the route graph, City sidewalks, trails, plow log). Your runs, home location, keys and certificates are never copied; the command refuses to deploy if one shows up. Hosted, nothing is saved on the server: each browser sends its own storm time, and GPX files are made in the browser. Times are St. John's time (the server runs on UTC, so the entry point sets Newfoundland time).

The hosted coach is the free offline one. To use Gemini there, add the key to the Vercel project (inside `data/deploy/winter-run-map`, run `vercel env add GEMINI_API_KEY production`, then `python run.py vercel`). Anyone with the link could then use your key's free quota. Chat follow-ups ("make it 6k") can lose context on the hosted version when Vercel starts a fresh server between messages.

## Install it as an app (PWA)

Open https://winter-run-map.vercel.app (the full app) or https://vib01.github.io/walkability/ (map only) on your phone:
- **Android (Chrome/Edge):** tap **Install app** at the top of the panel, or browser menu > Install app.
- **iPhone (Safari):** Share > **Add to Home Screen**.
- **Computer (Chrome/Edge):** the install icon in the address bar, or **Install app**. This also works for the full app at http://localhost:8000.

It opens full-screen from the home screen and works offline: the page and clearing data are cached, along with the map tiles you've looked at (up to about 1,500 tiles). Route planning, the coach and GPX downloads need a connection to the app. Each `publish` or `build` stamps a new version, and installed copies update the next time they open online.

On the phone over Wi-Fi (`serve --lan --https`), the self-signed certificate means the browser won't install the full app or cache it offline. Use the GitHub Pages version on the phone for that.

## Online map (GitHub Pages)

`python run.py publish` writes a public, map-only copy to `docs/`. Commit and push it, and GitHub Pages (Settings > Pages > Deploy from branch: `main`, folder `/docs`) serves it at https://vib01.github.io/walkability/. It shows the cleared-sidewalk network, trails, and storm timing. Route planning and the coaches need the Python app, so the online page explains how to run it instead. Your runs are never included: they would show where you live. Rerun `publish` and push to update the online map (for example after `fetch` or during a storm with fresh plow logs).

## During a storm: log the plows

The City map only shows where plows are right now. To build up a history, leave this running:
```
python run.py log-plows --every 120
```
Then run `python run.py build` to rebuild the map. Any segment that a sidewalk machine passed after the storm ended turns dark green.

Run `python run.py plow-types` during a storm and check which `VehicleType` values are sidewalk machines. Edit `SIDEWALK_VEHICLE_KEYWORDS` in [winter_run_map/config.py](winter_run_map/config.py) to match. Until then, any plow that doesn't match is treated as a street plow, which adds a note to the segment but doesn't mark it cleared.

## Commands
| Command | What it does |
|---|---|
| `python run.py fetch` | Downloads the City layers and OSM trails (once a season is enough) |
| `python run.py fetch-trails` | Downloads only the trails (Overpass is slow, about 2 min) |
| `python run.py build [--runs DIR]` | Rebuilds the app page (`data/app/`, private). Without `--runs` it reuses the last runs |
| `python run.py publish` | Builds the public map for GitHub Pages into `docs/`. It never includes your runs |
| `python run.py log-plows` | Plow logger. Appends to `data/plow_log.jsonl` |
| `python -m unittest discover tests` | Offline tests (the JS scoring test needs Node) |

## Be honest about what it knows
- **Clearing hours per priority are guesses** (`CLEAR_HOURS` in config: 1A/school 12 h, 1 24 h, 2 48 h, 3 72 h, 4 120 h; ×1.5 above 25 cm). The City only commits to clearing most program sidewalks within 5 days. Your plow logs are how you correct these.
- **Priority doesn't mean cleared.** Only dark green comes from GPS.
- **Plow matching is approximate.** It uses GPS pings within 30 m, plus straight hops under 400 m between consecutive pings.
- **Residential streets aren't in the sidewalk program,** so they never show up.
- Trails come from OSM names. Major's Path to Windsor Lake isn't a named way in OSM, so it's missing.

## Layout
```
run.py                         CLI
winter_run_map/config.py       every tunable
winter_run_map/fetch_city.py   ArcGIS layer -> GeoJSON (paginated)
winter_run_map/fetch_trails.py Overpass -> groomed trails
winter_run_map/plows.py        plow logger + segment matching
winter_run_map/runs.py         TCX/GPX parser
winter_run_map/build_map.py    bundles one self-contained HTML
winter_run_map/score.py        clearing status in Python (tested to match scoring.js)
winter_run_map/loops.py        Block 8: walk graph + loop builder + GPX
winter_run_map/places.py       landmarks / City geocoder / home
winter_run_map/server.py       the app: serves the page + /api/plan, /api/ask, /api/storm, GPX downloads
winter_run_map/elevation.py    City terrain grid download + bilinear sampling (+ self-check)
winter_run_map/tools.py        the 3 agent tools + system prompt (shared)
winter_run_map/agent.py        Block 9: Claude tool-use agent
winter_run_map/agent_gemini.py Block 9: Gemini function-calling agent
winter_run_map/coach_free.py   offline coach, no AI
winter_run_map/web/            scoring.js (shared with tests) + template.html
```

## Loop builder (Block 8)

```
pip install networkx
python run.py fetch-walk                      # OSM walking network, once (about 1 min, then cached)
python run.py set-home "47.57,-52.73"         # optional; saved in data/home.txt, never sent anywhere
python run.py storm-ended "2026-12-03 07:00"  # optional: when the snow stopped (add --big for >25 cm)
python run.py loop --start MUN --km 10 --avoid-steep --lit
python run.py loop --start "Downtown (Water St)" --km 10 --hilly   # hardest: max climbing
```
**Hills:** every edge has an elevation profile (sampled every 20 m from the terrain grid), so each loop reports its total climb and maximum grade. "Avoid hills" penalises grades over 3% and the City's steep flag. "Hardest" makes climbing *cheaper* on streets and groomed trails, never on ungroomed backcountry trail. From downtown it finds Bates Hill, Long's Hill, Church Hill, Garrison Hill and Prescott Street: about 290 m of climb in 10 km, against about 90 m on the flat setting.
You get three different loops, each with km, % on cleared sidewalk or groomed trail, steep metres, % lit, and the streets it uses. Each one is also saved as a GPX file in `data/routes/` for your watch. `--start` accepts `home`, a landmark (MUN, Quidi Vidi, Signal Hill, Bannerman Park, Mundy Pond, Kenny's Pond, Bowring Park, Avalon Mall, Long Pond…), a street address (via the City's geocoder), or `lat,lon`.

How it works: each edge of the OSM walking network is matched to the City sidewalk segment or groomed trail it runs along. Each edge then gets a cost based on its status (plowed 1.0, likely 1.1, groomed 1.15, in progress 2, not yet 6, streets outside the program 3 after a storm). With `--avoid-steep`, steep edges cost 6×. The router goes out on the cheapest path to a turnaround about half the distance away, and comes back a different way (reused streets cost 5×). It tries turnarounds in eight compass directions, then keeps the three best loops that differ from each other.

## Free coach (no API key, no cost)

```
python run.py coach "10k from MUN, flat, it's dark"
python run.py coach            # chat; follow-ups like "make it 6k" or "now avoid hills" work
```
This reads your request with pattern matching: distance (km, miles, "half marathon"), start ("from …"), "flat/icy/avoid hills", "dark/early/evening", "snow stopped at 7am", "over 25 cm/blizzard", and "tomorrow at 6". It then calls the same `get_conditions` and `plan_loop` tools as the Claude agent and explains the best loop from their numbers. It runs entirely on your computer. `python run.py ask` uses it automatically when no API key is set.

## Route agent on Gemini (free tier)

```
pip install google-genai
$env:GEMINI_API_KEY="your-key"        # free key: https://aistudio.google.com/apikey
python run.py gemini "10k from MUN, avoid hills, it's dark out"
python run.py gemini                  # interactive chat
```
This is the same agent design as the Claude version, built on the same three tools (`winter_run_map/tools.py`), and Gemini never sees coordinates. On first use, it sends each Gemini Flash model a tiny test request (newest first) and keeps the first one that answers. Free-tier keys often list models that are overloaded for them. The choice is saved in `data/gemini_model.txt`; delete that file to re-test. If a model starts failing mid-chat, it switches to the next one. Force a model with `$env:WRM_GEMINI_MODEL="..."`. If you hit "rate limit", that's the free tier's per-minute cap: wait a minute.

## Route agent on Claude (Block 9)

```
pip install anthropic
set ANTHROPIC_API_KEY=sk-ant-...      (PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-...")
python run.py ask "10k from MUN, avoid hills, it's dark out"
python run.py ask                     # interactive chat
```
Claude (`claude-sonnet-5-5`; change it with the `WRM_MODEL` env var) has three tools: `get_conditions`, `find_place` and `plan_loop`. **It never draws a route.** All the geometry comes from Block 8, and the model never sees coordinates, so it can only describe loops `plan_loop` returned. Server-side refusal fallback (`fallbacks: "default"`) is on. Expect a few cents per conversation.

**Known limitation:** OSM maps many main roads with separate sidewalk lines. A "different way back" can therefore be the opposite sidewalk of the same road, which makes it effectively out-and-back. Check the `via` list, or the GPX file, if you want a true loop.

## Next ideas
Lit-street overlay from OSM `lit=yes`, runner ice reports, true loop finding (beyond out-and-back).
