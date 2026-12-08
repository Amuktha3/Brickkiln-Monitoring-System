"""Dataset 5 - Sentinel-2 L2A time series per kiln (Microsoft Planetary Computer STAC API, no account).

v2 - batched. Kilns are grouped into grid cells (--cell-deg, default 0.05 deg ~ 5 km). For each cell:
  1. ONE STAC search for all S2 L2A scenes over the cell in [--start, --end] (scene cloud < --max-scene-cloud)
  2. scenes are grouped by calendar month and tried clearest-first
  3. per scene, ONE window covering every kiln in the cell is read for SCL (cloud mask) and, only if some
     kiln is clear there, for B04,B03,B02,B08; each kiln's --size x --size patch is cropped from it
  4. a kiln-month is filled by the first scene where that kiln's patch cloud <= --max-patch-cloud;
     at most --tries-per-month scenes are read per month
  5. saves data/interim/s2_timeseries/<kiln_id>.npz : x (T,4,H,W) uint16, dates, cloud_frac, scene_ids

Compared with v1 (every kiln searched and read separately, all scenes read) this is typically
10-50x faster in dense kiln belts. Re-runs skip kilns that already have a file.

  python scripts/05_fetch_sentinel2_timeseries.py --kilns "<csv>" --limit 200
  python scripts/05_fetch_sentinel2_timeseries.py --kilns "<csv>" --sample 2000      # random spread over India
  python scripts/05_fetch_sentinel2_timeseries.py --kilns "<csv>" --start 2024-10-01 --end 2025-05-31
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# GDAL settings for fast remote COG reads - must be set before rasterio is imported
for k, v in {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.TIF,.tiff",
    "GDAL_HTTP_MULTIPLEX": "YES",
    "GDAL_HTTP_VERSION": "2",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "VSI_CACHE": "TRUE",
    "GDAL_HTTP_MAX_RETRY": "4",
    "GDAL_HTTP_RETRY_DELAY": "1",
}.items():
    os.environ.setdefault(k, v)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, get_logger  # noqa: E402

log = get_logger("05_s2_timeseries")
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
BANDS = ["B04", "B03", "B02", "B08"]
BAD_SCL = np.array([0, 1, 3, 8, 9, 10])  # no-data, saturated, cloud shadow, cloud med/high, cirrus
OUT = INTERIM / "s2_timeseries"
GRID = 20.0  # snap windows to 20 m so 10 m bands and 20 m SCL share pixel edges


# ----------------------------------------------------------------------------- input
CANDIDATES = {
    "id": ["id", "kiln_id", "fid", "objectid", "uid"],
    "lat": ["lat", "latitude", "lat_approx", "y"],
    "lon": ["lon", "lng", "long", "longitude", "lon_approx", "x"],
}


def load_kilns(path: str, id_col: str, lat_col: str, lon_col: str) -> pd.DataFrame:
    """Read a kiln CSV and find id/lat/lon columns case-insensitively; make ids if none exist."""
    with open(path, "rb") as f:
        head = f.read(200).lstrip()
    if head.startswith(b"<"):
        sys.exit(f"{path} is an XML/HTML error page, not a CSV. Delete it and use the GitHub APAD file.")
    df = pd.read_csv(path, low_memory=False)
    lower = {c.lower().strip(): c for c in df.columns}
    picked = {}
    for role, given in (("id", id_col), ("lat", lat_col), ("lon", lon_col)):
        for name in [given.lower(), *CANDIDATES[role]]:
            if name in lower:
                picked[role] = lower[name]
                break
    if "lat" not in picked or "lon" not in picked:
        sys.exit(f"Could not find lat/lon columns in {path}. Columns are: {list(df.columns)}\n"
                 "Pass them with --lat-col and --lon-col.")
    out = pd.DataFrame({
        "id": df[picked["id"]].astype(str) if "id" in picked else [f"row{i:06d}" for i in range(len(df))],
        "lat": pd.to_numeric(df[picked["lat"]], errors="coerce"),
        "lon": pd.to_numeric(df[picked["lon"]], errors="coerce"),
    })
    n0 = len(out)
    out = out.dropna(subset=["lat", "lon"]).drop_duplicates("id")
    log.info("Kiln file: %d rows, using columns %s (%d dropped for missing coords/duplicate ids)",
             len(out), picked, n0 - len(out))
    return out


# ----------------------------------------------------------------------------- raster I/O
class RasterReader:
    """Reads a ground window from a remote COG, resampled to an exact pixel grid."""

    def __init__(self):
        import rasterio  # noqa: F401  (fail early if missing)

    @staticmethod
    def project(lons, lats, crs):
        from pyproj import Transformer

        return Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(lons, lats)

    @staticmethod
    def crs_of(href):
        import rasterio

        with rasterio.open(href) as ds:
            return ds.crs

    @staticmethod
    def read(href, bounds, shape):
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.windows import from_bounds

        with rasterio.open(href) as ds:
            win = from_bounds(*bounds, transform=ds.transform)
            return ds.read(1, window=win, out_shape=shape, boundless=True, fill_value=0,
                           resampling=Resampling.nearest)


def cell_window(xs, ys, half_m):
    """Union bounds (minx, miny, maxx, maxy) covering all patches, snapped to the 20 m grid."""
    minx = math.floor((min(xs) - half_m) / GRID) * GRID
    miny = math.floor((min(ys) - half_m) / GRID) * GRID
    maxx = math.ceil((max(xs) + half_m) / GRID) * GRID
    maxy = math.ceil((max(ys) + half_m) / GRID) * GRID
    return minx, miny, maxx, maxy


def crop_offsets(x, y, bounds, size):
    """Row/col of the top-left of a size x size 10 m patch centred on (x, y) inside the union window."""
    minx, _, _, maxy = bounds
    half = size / 2
    col = int(round((x - minx) / 10 - half))
    row = int(round((maxy - y) / 10 - half))
    return row, col


def process_scene(item, kilns, need, size, max_cloud, reader):
    """Read one scene for the kilns in `need`; return {kiln_id: (cloud, patch)} for clear ones."""
    crs = item.properties.get("proj:epsg")
    crs = f"EPSG:{crs}" if crs else reader.crs_of(item.assets["B04"].href)
    sub = kilns.loc[need]
    xs, ys = reader.project(sub.lon.values, sub.lat.values, crs)
    bounds = cell_window(xs, ys, size * 10 / 2)
    shape = (int(round((bounds[3] - bounds[1]) / 10)), int(round((bounds[2] - bounds[0]) / 10)))

    scl = reader.read(item.assets["SCL"].href, bounds, shape)
    clear = {}
    for kid, x, y in zip(sub.index, xs, ys):
        r, c = crop_offsets(x, y, bounds, size)
        p = scl[r:r + size, c:c + size]
        cloud = float(np.isin(p, BAD_SCL).mean()) if p.size else 1.0
        if cloud <= max_cloud:
            clear[kid] = (cloud, r, c)
    if not clear:
        return {}
    stack = np.stack([reader.read(item.assets[b].href, bounds, shape) for b in BANDS])
    return {kid: (cloud, stack[:, r:r + size, c:c + size].astype(np.uint16))
            for kid, (cloud, r, c) in clear.items()}


def process_cell(cell_kilns: pd.DataFrame, args, catalog, reader) -> list[dict]:
    kilns = cell_kilns.set_index("id")
    pad = 0.01
    bbox = [kilns.lon.min() - pad, kilns.lat.min() - pad, kilns.lon.max() + pad, kilns.lat.max() + pad]
    items = list(catalog.search(
        collections=["sentinel-2-l2a"], bbox=bbox, datetime=f"{args.start}/{args.end}",
        query={"eo:cloud_cover": {"lt": args.max_scene_cloud}}, max_items=500,
    ).items())

    by_month = defaultdict(list)
    for it in items:
        by_month[it.datetime.strftime("%Y-%m")].append(it)

    results = {kid: [] for kid in kilns.index}  # kid -> [(date, cloud, scene_id, patch)]
    reads = 0
    for month in sorted(by_month):
        cands = sorted(by_month[month], key=lambda it: it.properties.get("eo:cloud_cover", 100))
        need = list(kilns.index)
        for it in cands[: args.tries_per_month]:
            covered = [k for k in need if _in_bbox(it.bbox, kilns.at[k, "lon"], kilns.at[k, "lat"])]
            if not covered:
                continue
            try:
                got = process_scene(it, kilns, covered, args.size, args.max_patch_cloud, reader)
                reads += 1
            except Exception as e:  # transient network error or missing asset
                log.debug("scene %s failed: %s", it.id, e)
                continue
            for kid, (cloud, patch) in got.items():
                results[kid].append((it.datetime.strftime("%Y-%m-%d"), cloud, it.id, patch))
            need = [k for k in need if k not in got]
            if not need:
                break

    summary = []
    for kid, obs in results.items():
        if obs:
            obs.sort(key=lambda o: o[0])
            np.savez_compressed(
                OUT / f"{_safe(kid)}.npz",
                x=np.stack([o[3] for o in obs]), dates=np.array([o[0] for o in obs]),
                cloud_frac=np.array([o[1] for o in obs], dtype=np.float32),
                scene_ids=np.array([o[2] for o in obs]), bands=np.array(BANDS),
                lat=kilns.at[kid, "lat"], lon=kilns.at[kid, "lon"],
            )
        summary.append({"id": kid, "n_obs": len(obs), "months_available": len(by_month), "scenes_read": reads})
    return summary


def _in_bbox(bbox, lon, lat):
    return bbox is None or (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3])


def _safe(kid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(kid))


def make_cells(df: pd.DataFrame, cell_deg: float) -> list[pd.DataFrame]:
    key = (np.floor(df.lat / cell_deg).astype(int).astype(str) + "_"
           + np.floor(df.lon / cell_deg).astype(int).astype(str))
    return [g for _, g in df.groupby(key)]


# ----------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kilns", required=True, help="CSV with id, lat, lon (column names auto-detected)")
    ap.add_argument("--id-col", default="id")
    ap.add_argument("--lat-col", default="lat")
    ap.add_argument("--lon-col", default="lon")
    ap.add_argument("--start", default="2023-10-01")
    ap.add_argument("--end", default="2025-06-30")
    ap.add_argument("--size", type=int, default=64, help="patch size in 10 m pixels (64 = 640 m)")
    ap.add_argument("--max-scene-cloud", type=float, default=40)
    ap.add_argument("--max-patch-cloud", type=float, default=0.05)
    ap.add_argument("--tries-per-month", type=int, default=3)
    ap.add_argument("--cell-deg", type=float, default=0.05, help="grouping cell size in degrees")
    ap.add_argument("--limit", type=int, default=None, help="first N kilns")
    ap.add_argument("--sample", type=int, default=None, help="random N kilns (seed 0), spread geographically")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    import planetary_computer
    import pystac_client

    df = load_kilns(args.kilns, args.id_col, args.lat_col, args.lon_col)
    if args.sample:
        df = df.sample(min(args.sample, len(df)), random_state=0)
    if args.limit:
        df = df.head(args.limit)
    OUT.mkdir(parents=True, exist_ok=True)
    if not args.overwrite:
        done = {p.stem for p in OUT.glob("*.npz")}
        before = len(df)
        df = df[~df.id.map(_safe).isin(done)]
        if before - len(df):
            log.info("Skipping %d kilns that already have a file", before - len(df))
    if df.empty:
        log.info("Nothing to do.")
        return

    cells = make_cells(df, args.cell_deg)
    log.info("Fetching %d kilns in %d cells (%.1f kilns/cell), %s..%s",
             len(df), len(cells), len(df) / len(cells), args.start, args.end)
    catalog = pystac_client.Client.open(STAC, modifier=planetary_computer.sign_inplace)
    reader = RasterReader()

    summary, t0, n_done = [], time.time(), 0
    with ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(process_cell, c, args, catalog, reader): len(c) for c in cells}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                summary.extend(f.result())
            except Exception as e:
                log.warning("cell failed (%d kilns): %s", futs[f], e)
            n_done += futs[f]
            rate = n_done / max(time.time() - t0, 1) * 60
            log.info("  cells %d/%d | kilns %d/%d | %.1f kilns/min", i, len(cells), n_done, len(df), rate)

    s = pd.DataFrame(summary)
    sp = OUT / "_summary.csv"
    if sp.exists() and not args.overwrite:
        s = pd.concat([pd.read_csv(sp, dtype={"id": str}), s]).drop_duplicates("id", keep="last")
    s.to_csv(sp, index=False)
    if len(s):
        log.info("Done. median clear months per kiln: %.0f | kilns with 0 obs: %d | summary: %s",
                 s.n_obs.median(), int((s.n_obs == 0).sum()), sp)


if __name__ == "__main__":
    main()
