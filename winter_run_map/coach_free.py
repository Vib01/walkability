"""Free, offline route coach: no API key, no account, no cost.

Same rule as the Claude agent: it never draws a route. It reads your request
with plain pattern matching, calls the same tools (get_conditions, plan_loop),
and explains the result from their numbers.
"""
import re
from datetime import datetime, timedelta

from . import places
from .tools import Toolbox

WORD_KM = {"half marathon": 21.1, "half-marathon": 21.1, "marathon": 42.2, "10k": 10, "5k": 5}
STEEP_WORDS = r"\b(flat|no hills?|avoid(ing)? hills?|not hilly|icy|ice|slippery|black ice|easy)\b"
HILL_WORDS = (r"\b(hardest|hard(est)? run|hilly|hills?|hill (workout|training|repeats)|max(imum)? climb\w*|"
              r"climb\w*|elevation|make it hurt|brutal|tough(est)?)\b")
DARK_WORDS = r"\b(dark|night|evening|late|early|before work|headlamp|lit|lights?)\b"
TRAIL_WORDS = r"\b(trails?|trail run\w*|off-?road|dirt|gravel|woods|east coast trail|grand concourse)\b"
BARE_WORDS = r"\b(no snow|snow'?s gone|bare|dry trails?|trails? (are|is) (dry|clear|bare)|snow-?free)\b"
STOP_WORDS = r"(,|\.|;|\bon (?:the )?trails?\b|\btrails?\b|\boff-?road|\bavoid|\bflat|\bhard|\bhill|\bmax|\bclimb|\btough|\bbrutal|\bit'?s\b|\bin the\b|\bbefore\b|\bafter\b|\btonight|\btomorrow|\bthis\b|\bwith\b|\bno\b|\bplease|\band\b|$)"

STATUS_WORDS = {
    "plowed": "plowed (GPS-confirmed)", "likely": "likely cleared", "program": "City-cleared route",
    "groomed": "groomed trail", "progress": "still being cleared", "not_yet": "not cleared yet",
    "ongoing": "storm still going", "unplanned": "outside the City's sidewalk program",
    "trail": "ungroomed trail",
}


def _hour(h, ampm):
    h = int(h)
    if ampm and ampm.lower().startswith("p") and h < 12:
        h += 12
    if ampm and ampm.lower().startswith("a") and h == 12:
        h = 0
    return h


def parse(text, now=None):
    """Pull start / km / flags / times out of a request. Returns a dict of plan_loop args."""
    now = now or datetime.now()
    t = " " + text.lower().replace("’", "'") + " "
    req = {}

    m = re.search(r"(\d+(?:\.\d+)?)\s*(km|k\b|kilomet\w*|mi\b|miles?)", t)
    if m:
        req["km"] = float(m.group(1)) * (1.609 if m.group(2).startswith("mi") else 1)
    else:
        for w, km in WORD_KM.items():
            if w in t:
                req["km"] = km
                break

    m = re.search(r"\b(?:from|starting (?:at|from)|start(?:ing)? at|leaving from|near)\s+(.+?)\s*" + STOP_WORDS, t)
    if m:
        req["start"] = m.group(1).strip(" '\"")
        # a landmark name can contain a stop word ("Signal Hill", "Quidi Vidi Lake Trail"): prefer the landmark
        after = t[m.start(1):]
        hit = max((k for k in places.LANDMARKS if after.startswith(k)), key=len, default=None)
        if hit:
            req["start"] = hit
    elif re.search(r"\b(home|my house|my place)\b", t):
        req["start"] = "home"

    if re.search(STEEP_WORDS, t):
        req["avoid_steep"] = True
        req["hilly"] = False
    elif re.search(HILL_WORDS, t):
        req["hilly"] = True
        req["avoid_steep"] = False
    if re.search(DARK_WORDS, t):
        req["prefer_lit"] = True
    if re.search(BARE_WORDS, t):
        req["bare_trails"] = True
    if re.search(TRAIL_WORDS, t) or req.get("bare_trails"):
        req["trails"] = True

    # "snow stopped at 7", "stopped snowing around 6am", "snow ended at 22:00"
    m = re.search(r"(?:snow(?:ing)? (?:stopped|ended|finished)|stopped snowing)\D{0,12}?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
    if m:
        end = now.replace(hour=_hour(m.group(1), m.group(3)), minute=int(m.group(2) or 0), second=0, microsecond=0)
        if end > now:
            end -= timedelta(days=1)
        req["storm_ended_at"] = end.strftime("%Y-%m-%dT%H:%M")
    if re.search(r"\b(over|more than|>)\s*25\s*cm\b|\bbig storm\b|\bblizzard\b|\bsnowmageddon\b", t):
        req["big_storm"] = True

    # "tomorrow at 6", "tomorrow morning", "at 6am"
    m = re.search(r"\btomorrow(?: morning)?(?: at)?\s*(\d{1,2})?(?::(\d{2}))?\s*(am|pm)?", t)
    if m:
        d = now + timedelta(days=1)
        h = _hour(m.group(1), m.group(3)) if m.group(1) else 6
        req["run_at"] = d.replace(hour=h, minute=int(m.group(2) or 0), second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M")
    return req


def _km_list(by_status, keys):
    parts = [f"{by_status[k]:.1f} km {STATUS_WORDS.get(k, k)}" for k in keys if by_status.get(k, 0) >= 0.1]
    return ", ".join(parts)


def describe(loop):
    s = loop["km_by_status"]
    return (f"Loop {loop['id']}: {loop['km']:.1f} km heading {loop['direction']}, "
            f"{loop['pct_cleared_or_groomed']:.0f}% on cleared sidewalk or groomed trail, "
            f"{loop.get('climb_m', 0)} m climb (max {loop.get('max_grade_pct', 0)}% grade), {loop['pct_lit']}% lit"
            + (f", {loop['trail_km']:.1f} km on trails" if loop.get("trail_km", 0) >= 0.1 else "") + ".\n"
            f"  via {' > '.join(loop['via'][:10])}")


class FreeCoach:
    def __init__(self, toolbox=None):
        self.tools = toolbox or Toolbox()
        self.last = {}

    def ask(self, text):
        req = {**self.last, **parse(text)}
        # follow-ups like "make it 8k" or "now avoid hills" reuse the last request
        if "start" not in req:
            req["start"] = "home" if places.home() else None
        if not req["start"]:
            return ("Where are you starting from? Say e.g. \"10k from MUN\", \"from 10 Elizabeth Ave\", "
                    "or set a home with: python run.py set-home \"47.57,-52.73\"")
        req.setdefault("km", 8.0)

        cond = self.tools.get_conditions(req.get("storm_ended_at"), req.get("big_storm"))
        if cond.get("is_dark_now") and "run_at" not in req:
            req.setdefault("prefer_lit", True)
        try:
            res = self.tools.plan_loop(**req)
        except ValueError as e:
            return f"Couldn't plan that: {e}"
        self.last = {k: v for k, v in req.items() if k != "run_at"}
        if not res["loops"]:
            return "No loop of that length fits the network from there. Try a different distance."

        best, rest = res["loops"][0], res["loops"][1:]
        lines = []
        # context
        if "hours_since_snow_stopped" in cond:
            lines.append(f"Snow stopped {cond['hours_since_snow_stopped']:.0f} h ago"
                         f"{' (big storm, slower clearing)' if cond.get('big_storm_over_25cm') else ''}.")
        else:
            lines.append("No storm set, so routes follow the City's clearing priority. "
                         "Tell me when the snow stopped for a real estimate.")
        flags = [f for f, on in (("avoiding hills", req.get("avoid_steep")), ("finding the hardest climbs", req.get("hilly")),
                                 ("preferring lit streets", req.get("prefer_lit")), ("on trails", req.get("trails"))) if on]
        lines.append(f"Planning {req['km']:.1f} km from {res['start']}" + (f", {' and '.join(flags)}" if flags else "") + ".")
        # pick
        lines.append("\nBest pick: " + describe(best))
        risky = _km_list(best["km_by_status"], ["not_yet", "progress", "ongoing", "unplanned"]
                         + (["trail"] if res.get("snow_on_trails") else []))
        if risky:
            lines.append(f"  Heads up: {risky}.")
        if req.get("hilly") and cond.get("hours_since_snow_stopped") is not None:
            lines.append("  Steep sidewalks are the iciest after a storm. Shorten your stride on the descents, or wear traction.")
        if req.get("trails"):
            lines.append("  Snow season, so only groomed trails count. Say \"trails are bare\" if they're clear."
                         if res.get("snow_on_trails") else "  Trails treated as clear (no snow).")
        if best["steep_m"] > 0 and not req.get("hilly"):
            lines.append(f"  {best['steep_m']} m is on streets the City flags as steep. Expect ice there.")
        lines.append(f"  GPX for your watch: {best['gpx']}" if best.get("gpx")
                     else "  GPX for your watch: tap Download GPX on the route card.")
        for l in rest:
            lines.append("\nAlso: " + describe(l))
        if "plowed" not in best["km_by_status"]:
            lines.append("\n(Clearing status is an estimate from the City's priority list, not GPS-confirmed.)")
        if cond.get("is_dark_now"):
            lines.append(f"It's dark now (sunrise {cond['sunrise']}). Wear lights.")
        return "\n".join(lines)


def chat_cli(first=None):
    coach = FreeCoach()
    print("Free winter run coach (offline, no API key). Blank line to quit.\n"
          'Try: "10k from MUN, flat, it\'s dark"  or  "8k from Quidi Vidi, snow stopped at 7am"')
    q = first
    while True:
        if not q:
            try:
                q = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if not q:
                return
        print("\ncoach> " + coach.ask(q))
        q = None
