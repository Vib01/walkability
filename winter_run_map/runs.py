"""Block 4: your own runs from TCX / GPX files."""
from datetime import datetime
from pathlib import Path

from lxml import etree

from . import config
from .geo import dist_m

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _parse_time(s):
    try:
        return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def parse_file(path):
    """Return (start_datetime, [(lon, lat), ...]) for a .tcx or .gpx file."""
    root = etree.parse(str(path), _PARSER).getroot()
    pts, start = [], None
    if path.suffix.lower() == ".gpx":
        for el in root.iter():
            if _local(el.tag) == "trkpt":
                pts.append((float(el.get("lon")), float(el.get("lat"))))
                if start is None:
                    for c in el:
                        if _local(c.tag) == "time":
                            start = _parse_time(c.text)
    else:  # TCX
        for el in root.iter():
            name = _local(el.tag)
            if name == "Lap" and start is None:
                start = _parse_time(el.get("StartTime", ""))
            elif name == "Position":
                vals = {_local(c.tag): c.text for c in el}
                if "LatitudeDegrees" in vals and "LongitudeDegrees" in vals:
                    pts.append((float(vals["LongitudeDegrees"]), float(vals["LatitudeDegrees"])))
            elif name == "Id" and start is None:
                start = _parse_time(el.text or "")
    return start, pts


def simplify(pts, min_m=None):
    min_m = config.RUN_SIMPLIFY_M if min_m is None else min_m
    if not pts:
        return []
    out = [pts[0]]
    for p in pts[1:]:
        if dist_m(out[-1], p) >= min_m:
            out.append(p)
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return out


def load_runs(folder):
    """All TCX/GPX runs in a folder -> GeoJSON features tagged winter/summer."""
    folder = Path(folder)
    feats, skipped = [], 0
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".tcx", ".gpx"))
    for path in files:
        try:
            start, pts = parse_file(path)
        except etree.XMLSyntaxError:
            skipped += 1
            continue
        pts = simplify(pts)
        if len(pts) < 2:
            skipped += 1
            continue
        km = sum(dist_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) / 1000
        season = "winter" if start and start.month in config.WINTER_MONTHS else "other"
        feats.append({"type": "Feature",
                      "geometry": {"type": "LineString",
                                   "coordinates": [[round(x, 5), round(y, 5)] for x, y in pts]},
                      "properties": {"file": path.name, "season": season,
                                     "date": start.date().isoformat() if start else "",
                                     "km": round(km, 2)}})
    return feats, skipped
