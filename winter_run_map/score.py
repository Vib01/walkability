"""Python twin of web/scoring.js: the clearing status of one sidewalk segment.

Kept deliberately identical in logic. tests/test_offline.py runs the same
cases through both implementations.
"""
import json
from datetime import datetime

from . import config

CONDITIONS = config.DATA / "conditions.json"


def status(priority, steep=False, plow_sidewalk=None, *, storm_end, at, big_storm=False):
    """All times are unix seconds. Returns one of:
    priority | ongoing | plowed | likely | progress | not_yet
    """
    pr = str(priority or "").strip() or "4"
    if storm_end is None:
        return "priority"
    if at < storm_end:
        return "ongoing"
    if plow_sidewalk and storm_end <= plow_sidewalk <= at:
        return "plowed"
    need = config.CLEAR_HOURS.get(pr, config.CLEAR_HOURS["4"]) * (config.BIG_STORM_FACTOR if big_storm else 1)
    h = (at - storm_end) / 3600
    if h >= need:
        return "likely"
    if h >= need / 2:
        return "progress"
    return "not_yet"


def hours_to_clear(priority, *, storm_end, at, big_storm=False):
    pr = str(priority or "").strip() or "4"
    need = config.CLEAR_HOURS.get(pr, config.CLEAR_HOURS["4"]) * (config.BIG_STORM_FACTOR if big_storm else 1)
    return max(0.0, need - (at - storm_end) / 3600)


# ---- the "current storm" setting shared by the CLI and the agent ----------
def load_conditions():
    if CONDITIONS.exists():
        return json.loads(CONDITIONS.read_text(encoding="utf-8"))
    return {"storm_end": None, "big_storm": False}


def save_conditions(storm_end_iso, big_storm=False):
    """storm_end_iso: local 'YYYY-MM-DD HH:MM' (or ISO), or None to clear."""
    ts = None
    if storm_end_iso:
        dt = datetime.fromisoformat(storm_end_iso.replace("Z", "+00:00"))
        ts = int(dt.timestamp())  # naive = this computer's local time (Newfoundland)
    data = {"storm_end": ts, "big_storm": bool(big_storm)}
    if not config.READ_ONLY:  # hosted: each browser sends its storm time with every request instead
        CONDITIONS.parent.mkdir(parents=True, exist_ok=True)
        CONDITIONS.write_text(json.dumps(data), encoding="utf-8")
    return data
