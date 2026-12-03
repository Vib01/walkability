"""The app: map + route planner + coach chat in the browser.

    python run.py serve            # this computer only: http://localhost:8000
    python run.py serve --lan      # also reachable from your phone on the same Wi-Fi

Endpoints (JSON):
    GET  /api/info         which coach is active, landmarks, current storm setting
    POST /api/plan         {start, km, avoid_steep, prefer_lit, storm_ended_at, big_storm, run_at}
    POST /api/ask          {session, message} -> {reply, plan}
    POST /api/storm        {storm_ended_at|null, big_storm}
    GET  /gpx/<file>.gpx   download a planned loop for your watch
"""
import functools
import gzip
import http.server
import json
import os
import re
import secrets
import socket
import threading
import traceback
import webbrowser
from urllib.parse import unquote, urlparse

from . import config, loops, places, score
from .tools import Toolbox

_sessions = {}
_sessions_lock = threading.Lock()
MAX_BODY = 64 * 1024


def coach_kind():
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    return "free"


def _new_coach():
    if coach_kind() == "gemini":
        from .agent_gemini import GeminiCoach
        return GeminiCoach(verbose=False)
    from .coach_free import FreeCoach
    return FreeCoach()


def _coach(session):
    with _sessions_lock:
        if session not in _sessions:
            if len(_sessions) > 50:  # tiny app, keep memory bounded
                _sessions.pop(next(iter(_sessions)))
            _sessions[session] = _new_coach()
        return _sessions[session]


def _plan_for_ui(plan):
    """Trim a plan to what the browser draws: lat/lon pairs, stats, GPX link."""
    if not plan:
        return None
    out = {"start": plan["start"], "start_latlon": plan["start_lonlat"][::-1],
           "snow_on_trails": plan.get("snow_on_trails", True), "loops": []}
    for l in plan["loops"]:
        item = {k: v for k, v in l.items() if k not in ("coords", "gpx")}
        item["latlon"] = [[round(y, 5), round(x, 5)] for x, y in l["coords"]]
        if l.get("gpx"):
            item["gpx_url"] = "/gpx/" + os.path.basename(l["gpx"])
        out["loops"].append(item)
    return out


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".webmanifest": "application/manifest+json", ".js": "text/javascript"}

    def end_headers(self):
        if self.path.split("?")[0].endswith("/sw.js"):  # installed copies must see new versions promptly
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(config.OUT_HTML.parent), **kw)

    def log_message(self, fmt, *args):  # quieter console
        if "/api/" in str(args[0] if args else "") or fmt.startswith("code"):
            super().log_message(fmt, *args)

    # ---- helpers --------------------------------------------------------
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    _gz = {}  # (mtime) -> compressed page: the map data is ~3 MB raw, ~5x smaller gzipped

    def _gzip_page(self):
        f = config.OUT_HTML
        if not f.is_file():
            return super().do_GET()
        key = f.stat().st_mtime
        if key not in Handler._gz:
            Handler._gz = {key: gzip.compress(f.read_bytes(), compresslevel=6)}
        body = Handler._gz[key]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # ---- routes ---------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/info":
            cond = score.load_conditions()
            return self._json({
                "coach": coach_kind(),
                "landmarks": sorted({v[0] for v in places.LANDMARKS.values()}),
                "home_set": places.home() is not None,
                "storm_end": cond["storm_end"], "big_storm": cond["big_storm"],
            })
        if path in ("/", "/index.html") and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            return self._gzip_page()
        if path.startswith("/gpx/"):
            name = unquote(path[5:])
            f = loops.ROUTES / name
            if not re.fullmatch(r"[\w\-.]+\.gpx", name) or not f.is_file():
                return self._json({"error": "not found"}, 404)
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/gpx+xml")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/plan":
                tb = Toolbox()
                args = {k: body.get(k) for k in ("start", "km", "avoid_steep", "prefer_lit", "hilly", "trails", "bare_trails",
                                                 "storm_ended_at", "big_storm", "run_at") if body.get(k) not in (None, "")}
                if not args.get("start"):
                    raise ValueError("Pick a start point.")
                tb.plan_loop(**args)
                return self._json({"plan": _plan_for_ui(tb.last_plan)})
            if path == "/api/ask":
                msg = str(body.get("message", "")).strip()[:500]
                if not msg:
                    raise ValueError("Type a question.")
                coach = _coach(str(body.get("session") or "default")[:64])
                if "storm_ended_at" in body or "big_storm" in body:  # the browser's storm setting
                    coach.tools.storm_default = (body.get("storm_ended_at") or None, bool(body.get("big_storm")))
                reply = coach.ask(msg)
                return self._json({"reply": reply, "plan": _plan_for_ui(coach.tools.last_plan), "coach": coach_kind()})
            if path == "/api/storm":
                c = score.save_conditions(body.get("storm_ended_at") or None, bool(body.get("big_storm")))
                return self._json(c)
            return self._json({"error": "not found"}, 404)
        except ValueError as e:
            print(f"  ! {path} rejected: {e}  (request: {json.dumps(body)[:300] if 'body' in locals() else '?'})")
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # show a readable message in the UI, full trace in the console
            traceback.print_exc()
            msg = getattr(e, "message", None) or str(e)
            code = getattr(e, "code", None)
            if code == 429:
                msg = "The AI's free-tier limit was hit. Wait a minute, or use the planner above (it's free)."
            return self._json({"error": f"Something went wrong: {msg}"}, 500)


def _lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _self_signed_cert(ip):
    """A self-signed certificate (made once, kept in data/), so phones treat the page as secure
    and allow 'My location'. The phone will warn once; accept it to continue."""
    cert, key = config.DATA / "https_cert.pem", config.DATA / "https_key.pem"
    if cert.exists() and key.exists():
        return cert, key
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Winter Run Map (local)")])
    alt = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if ip:
        alt.append(x509.IPAddress(ipaddress.ip_address(ip)))
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName(alt), critical=False)
         .sign(k, hashes.SHA256()))
    config.DATA.mkdir(parents=True, exist_ok=True)
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    return cert, key


def serve(port=8000, lan=False, open_browser=True, https=False):
    host = "0.0.0.0" if lan else "127.0.0.1"
    httpd = http.server.ThreadingHTTPServer((host, port), Handler)
    scheme = "http"
    if https:
        import ssl
        cert, key = _self_signed_cert(_lan_ip() if lan else None)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        scheme = "https"
    threading.Thread(target=lambda: Toolbox().G, daemon=True).start()  # warm the route graph
    url = f"{scheme}://localhost:{port}/"
    print(f"Winter Run Map running at {url}")
    if lan and _lan_ip():
        print(f"On your phone (same Wi-Fi): {scheme}://{_lan_ip()}:{port}/")
        if https:
            print("  The phone will warn that the certificate isn't trusted (it's made on this computer).")
            print("  Tap 'Advanced' > 'Proceed'. After that, 'My location' works.")
        else:
            print("  For 'My location' on the phone, restart with --lan --https.")
    print(f"Coach: {'Gemini' if coach_kind() == 'gemini' else 'free offline coach (set GEMINI_API_KEY for Gemini)'}")
    print("Ctrl+C to stop.")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
