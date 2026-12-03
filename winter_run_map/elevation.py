"""Elevation from the City's 3 m terrain model (Mapcentre/DEM_2013).

The point-sampling endpoint only accepts ~20 points per request, so instead we
download the walking area once as a raw float32 grid (4 tiles, ~25 MB, cached in
data/raw/dem.npy) and read elevations from it locally with bilinear interpolation.
"""
import json

import numpy as np
import requests

from . import config

EXPORT = f"{config.CITY}/Mapcentre/DEM_2013/ImageServer/exportImage"
DEM_NPY = config.RAW / "dem.npy"
DEM_META = config.RAW / "dem.json"
PIXEL_DEG_LAT = 6 / 110_540   # ~6 m
NODATA = -9999.0


def _tile(bbox, w, h, session):
    s, west, n, e = bbox
    r = session.get(EXPORT, params={
        "bbox": f"{west},{s},{e},{n}", "bboxSR": 4326, "imageSR": 4326, "size": f"{w},{h}",
        "format": "bsq", "pixelType": "F32", "noData": NODATA,
        "interpolation": "RSP_BilinearInterpolation", "f": "image",
    }, headers={"User-Agent": config.USER_AGENT}, timeout=300)
    r.raise_for_status()
    need = w * h * 4
    if len(r.content) < need:
        raise RuntimeError(f"DEM tile too small ({len(r.content)} bytes, expected {need})")
    return np.frombuffer(r.content[:need], dtype="<f4").reshape(h, w)  # row 0 = north edge


def download(bbox, tiles=2):
    """Fetch bbox=(south, west, north, east) as a tiles x tiles mosaic. Returns (grid, meta)."""
    s, w, n, e = bbox
    # Pixels must be square *in degrees*: ArcGIS otherwise stretches the extent to make them
    # square and the grid no longer lines up with the bbox. (~6 m N-S, ~4 m E-W here.)
    px = PIXEL_DEG_LAT
    W, H = int(round((e - w) / px / tiles)) * tiles, int(round((n - s) / px / tiles)) * tiles
    w, n = e - W * px, s + H * px  # snap the bbox to whole pixels
    tw, th = W // tiles, H // tiles
    grid = np.empty((H, W), dtype="<f4")
    sess = requests.Session()
    for ty in range(tiles):          # ty = 0 is the northern row of tiles
        for tx in range(tiles):
            tb = (n - (ty + 1) * (n - s) / tiles, w + tx * (e - w) / tiles,
                  n - ty * (n - s) / tiles, w + (tx + 1) * (e - w) / tiles)
            grid[ty * th:(ty + 1) * th, tx * tw:(tx + 1) * tw] = _tile(tb, tw, th, sess)
            print(f"    terrain tile {ty * tiles + tx + 1}/{tiles * tiles}", end="\r")
    print()
    meta = {"south": s, "west": w, "north": n, "east": e, "width": W, "height": H}
    return grid, meta


CHECK_POINTS = [(-52.73519, 47.57328), (-52.68037, 47.57213), (-52.7080, 47.5640),
                (-52.7046, 47.5683), (-52.7180, 47.5600), (-52.7548, 47.5221), (-52.6894, 47.5812)]
SAMPLES = f"{config.CITY}/Mapcentre/DEM_2013/ImageServer/getSamples"


def verify(grid, meta, tol_m=3.0):
    """Compare the grid with the City's own point samples (MUN, Signal Hill, downtown...)."""
    r = requests.post(SAMPLES, data={
        "geometry": json.dumps({"points": CHECK_POINTS, "spatialReference": {"wkid": 4326}}),
        "geometryType": "esriGeometryMultipoint", "returnFirstValueOnly": "true", "f": "json"},
        headers={"User-Agent": config.USER_AGENT}, timeout=60)
    r.raise_for_status()
    truth = {s_["locationId"]: float(s_["value"]) for s_ in r.json()["samples"]}
    mine = sample_grid(grid, meta, CHECK_POINTS)
    worst = max(abs(mine[i] - t) for i, t in truth.items() if mine[i] is not None)
    if worst > tol_m:
        raise RuntimeError(f"terrain grid doesn't line up (off by {worst:.0f} m at a check point)")
    return worst


def ensure(bbox):
    if not (DEM_NPY.exists() and DEM_META.exists()):
        grid, meta = download(bbox)
        print(f"    terrain check vs City samples: max error {verify(grid, meta):.1f} m")
        DEM_NPY.parent.mkdir(parents=True, exist_ok=True)
        np.save(DEM_NPY, grid)
        DEM_META.write_text(json.dumps(meta), encoding="utf-8")
    return np.load(DEM_NPY), json.loads(DEM_META.read_text(encoding="utf-8"))


def sample_grid(grid, meta, points):
    """Bilinear elevation at [(lon, lat), ...]; None outside the grid or on no-data."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    H, W = grid.shape
    # pixel-centre coordinates
    fx = (pts[:, 0] - meta["west"]) / (meta["east"] - meta["west"]) * W - 0.5
    fy = (meta["north"] - pts[:, 1]) / (meta["north"] - meta["south"]) * H - 0.5
    x0, y0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
    ok = (x0 >= 0) & (y0 >= 0) & (x0 + 1 < W) & (y0 + 1 < H)
    x0c, y0c = np.clip(x0, 0, W - 2), np.clip(y0, 0, H - 2)
    dx, dy = fx - x0c, fy - y0c
    q = [grid[y0c, x0c], grid[y0c, x0c + 1], grid[y0c + 1, x0c], grid[y0c + 1, x0c + 1]]
    val = q[0] * (1 - dx) * (1 - dy) + q[1] * dx * (1 - dy) + q[2] * (1 - dx) * dy + q[3] * dx * dy
    bad = ~ok | np.any(np.stack(q) < -5, axis=0) | np.any(np.stack(q) > 400, axis=0)
    return [None if b else round(float(v), 1) for v, b in zip(val, bad)]
