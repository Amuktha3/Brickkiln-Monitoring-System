"""Phase 1/2 audit: what did we actually download, and can the datasets be joined?

Runs on whatever exists under data/ (skips missing sources) and writes data/reports/audit.md.

Checks
  SentinelKilnDB  tiles/boxes per split and class vs the published counts; duplicate boxes from
                  overlapping tiles merged into unique kilns -> data/interim/skdb_kilns_dedup.csv
  Geo anchor      tests whether the tile-name lat/lon is the tile CENTRE or TOP-LEFT corner by
                  checking which hypothesis puts detected kilns closer to APAD GPS points
  APAD            files, columns, row counts, kiln-type/status values, nulls, coordinate sanity
  Match preview   share of APAD kilns with an SKDB kiln within 50/100/200/500 m + type agreement
  WorldPop        CRS, resolution, extent, total population
  CPCB            stations with coordinates, pollutants, time span
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, RAW, REPORTS, get_logger  # noqa: E402
from geomkin.kilnlabels import CLASSES, pixel_to_latlon  # noqa: E402

log = get_logger("06_audit")
PUBLISHED = {"tiles": 114_300, "boxes": 97_648, "kilns": 62_671,
             "classes": {"CFCBK": 1_944, "FCBK": 33_963, "Zigzag": 26_764}}
lines: list[str] = []


def h(t):
    lines.append(f"\n## {t}\n")


def p(t=""):
    lines.append(t)


def table(df: pd.DataFrame):
    try:
        lines.append(df.to_markdown(index=False))
    except ImportError:  # tabulate not installed
        lines.append("```\n" + df.to_string(index=False) + "\n```")


def to_xy(lat, lon, lat0):
    """Equirectangular metres - good enough for neighbour searches within a region."""
    return np.c_[np.radians(lon) * 6_371_000 * np.cos(np.radians(lat0)), np.radians(lat) * 6_371_000]


def dedup(boxes: pd.DataFrame, radius_m: float = 40.0) -> pd.DataFrame:
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    lat0 = boxes.lat_approx.mean()
    xy = to_xy(boxes.lat_approx.values, boxes.lon_approx.values, lat0)
    pairs = cKDTree(xy).query_pairs(radius_m, output_type="ndarray")
    n = len(boxes)
    g = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else coo_matrix((n, n))
    _, comp = connected_components(g, directed=False)
    b = boxes.assign(comp=comp)
    agg = b.groupby("comp").agg(lat=("lat_approx", "mean"), lon=("lon_approx", "mean"),
                                n_boxes=("box_id", "size"), n_classes=("class", "nunique"),
                                cls=("class", lambda s: s.mode().iat[0]),
                                splits=("split", lambda s: ",".join(sorted(set(s)))))
    agg = agg.reset_index(drop=True)
    agg.insert(0, "id", [f"SK{i:06d}" for i in range(len(agg))])
    return agg.rename(columns={"cls": "class"})


def nearest_m(src_lat, src_lon, dst_lat, dst_lon):
    from scipy.spatial import cKDTree

    lat0 = float(np.mean(dst_lat))
    d, idx = cKDTree(to_xy(dst_lat, dst_lon, lat0)).query(to_xy(src_lat, src_lon, lat0))
    return d, idx


# ------------------------------------------------------------------ sections
def audit_skdb():
    tiles_p, kilns_p = INTERIM / "skdb_tiles.csv", INTERIM / "skdb_kilns.csv"
    h("1. SentinelKilnDB")
    if not tiles_p.exists():
        p("_Not found - run scripts/01_download_sentinelkilndb.py_")
        return None, None
    tiles, boxes = pd.read_csv(tiles_p), pd.read_csv(kilns_p)
    per_split = tiles.groupby("split").agg(tiles=("image_name", "size"),
                                           tiles_with_kilns=("n_boxes", lambda s: int((s > 0).sum())),
                                           boxes=("n_boxes", "sum")).reset_index()
    table(per_split)
    p(f"\nTotals: {len(tiles):,} tiles (published {PUBLISHED['tiles']:,}), "
      f"{len(boxes):,} boxes (published {PUBLISHED['boxes']:,}), "
      f"{int((tiles.n_boxes == 0).sum()):,} negative tiles.")
    cls = boxes.groupby(["split", "class"]).size().unstack(fill_value=0)
    p("\nBoxes per class and split:\n")
    table(cls.reset_index())
    dupe_tiles = tiles.duplicated(["tile_lat", "tile_lon"]).sum()
    p(f"\nTiles sharing identical lat/lon names: {dupe_tiles:,}")

    kilns = dedup(boxes)
    kilns.to_csv(INTERIM / "skdb_kilns_dedup.csv", index=False)
    p(f"\n**Unique kilns after merging boxes within 40 m: {len(kilns):,}** "
      f"(published unique kilns {PUBLISHED['kilns']:,}). "
      f"Kilns seen in >1 tile: {(kilns.n_boxes > 1).sum():,}; with conflicting class labels: "
      f"{(kilns.n_classes > 1).sum():,}; spanning >1 split: {kilns.splits.str.contains(',').sum():,} "
      "(**train/test leakage risk - use a spatially blocked split**).")
    p("\nUnique kilns per class:\n")
    uc = kilns["class"].value_counts().rename_axis("class").reset_index(name="unique_kilns")
    uc["published"] = uc["class"].map(PUBLISHED["classes"])
    table(uc)
    p(f"\nBounding box of kilns: lat {kilns.lat.min():.3f}..{kilns.lat.max():.3f}, "
      f"lon {kilns.lon.min():.3f}..{kilns.lon.max():.3f}")
    return boxes, kilns


def load_apad() -> pd.DataFrame | None:
    files = [f for f in (RAW / "apad").rglob("*.csv") if f.name != "MANIFEST.csv"]
    h("2. APAD")
    if not files:
        p("_Not found - run scripts/02_download_apad.py_")
        return None
    frames, rows = [], []
    for f in files:
        try:
            df = pd.read_csv(f, low_memory=False)
        except Exception as e:
            rows.append({"file": str(f.relative_to(RAW / "apad")), "rows": "ERR", "columns": str(e)[:80]})
            continue
        rows.append({"file": str(f.relative_to(RAW / "apad")), "rows": len(df),
                     "columns": ", ".join(map(str, df.columns[:14])) + (" ..." if df.shape[1] > 14 else "")})
        cols = {c.lower(): c for c in df.columns}
        if "lat" in cols and "lon" in cols:
            d = df.rename(columns={cols["lat"]: "lat", cols["lon"]: "lon"})
            d["lat"] = pd.to_numeric(d["lat"], errors="coerce")
            d["lon"] = pd.to_numeric(d["lon"], errors="coerce")
            d = d.dropna(subset=["lat", "lon"])
            if d.empty:
                continue
            d["_file"] = str(f.relative_to(RAW / "apad"))
            frames.append(d)
    table(pd.DataFrame(rows))
    if not frames:
        p("\nNo APAD file had lat/lon columns.")
        return None

    # prefer a cleaned/corrected India file as the reference inventory
    def rank(d):
        n = d["_file"].iat[0].lower()
        return (("corrected" in n) * 4 + ("ind" in n) * 2 - ("fp" in n) * 3, len(d))

    ref = max(frames, key=rank)
    p(f"\nReference inventory used below: `{ref['_file'].iat[0]}` ({len(ref):,} rows)")
    for col in ("type", "status", "state", "country"):
        if col in ref:
            vc = ref[col].astype(str).value_counts().head(12)
            p(f"\n`{col}` values: " + ", ".join(f"{k} ({v:,})" for k, v in vc.items()))
    nulls = ref.isna().mean().mul(100).round(1)
    nulls = nulls[nulls > 0]
    if len(nulls):
        p("\nColumns with missing values (%): " + ", ".join(f"{k} {v}" for k, v in nulls.items()))
    bad = (~ref.lat.between(5, 40)) | (~ref.lon.between(60, 98))
    dup = ref.duplicated(["lat", "lon"]).sum()
    p(f"\nRows with coordinates outside South Asia: {int(bad.sum()):,}; exact duplicate coordinates: {dup:,}")
    emis = [c for c in ref.columns if c.lower().endswith("_t_yr")]
    if emis:
        p("\nEmission columns (t/yr) summary:\n")
        table(ref[emis].describe().T.round(2).reset_index().rename(columns={"index": "field"}))
    else:
        p("\nNo `*_t_yr` emission columns in the reference file - emissions are in the separate coal/biomass files.")
    return ref[~bad]


def map_apad_type(s: str) -> str | None:
    s = str(s).lower().strip()
    if "zig" in s or s == "zz":
        return "Zigzag"
    if "cfc" in s or "circular" in s:
        return "CFCBK"
    if "fcbk" in s or "fixed" in s or "bull" in s:
        return "FCBK"
    return None


def audit_anchor_and_match(boxes, kilns, apad):
    h("3. Geo-referencing check and SKDB-APAD match preview")
    if kilns is None or apad is None:
        p("_Needs both SentinelKilnDB and APAD._")
        return
    # restrict APAD to the SKDB footprint (+0.05 deg) for a fair comparison
    pad = 0.05
    p(f"SKDB kiln extent: lat {kilns.lat.min():.3f}..{kilns.lat.max():.3f}, "
      f"lon {kilns.lon.min():.3f}..{kilns.lon.max():.3f} ({len(kilns):,} kilns)  \n"
      f"APAD kiln extent: lat {apad.lat.min():.3f}..{apad.lat.max():.3f}, "
      f"lon {apad.lon.min():.3f}..{apad.lon.max():.3f} ({len(apad):,} kilns)\n")
    a = apad[apad.lat.between(kilns.lat.min() - pad, kilns.lat.max() + pad)
             & apad.lon.between(kilns.lon.min() - pad, kilns.lon.max() + pad)]
    if len(a) < 10:
        p(f"**Only {len(a)} APAD kilns fall inside the SKDB extent, so the match check is skipped.** "
          "If you ran script 01 with --max-rows, the sample may come from outside the Indo-Gangetic "
          "Plain (APAD covers only the IGP). Run the full SentinelKilnDB download and audit again. "
          "If the two extents above look swapped (lat≈70-90), the tile names are lon,lat: tell Claude.")
        return
    # anchor hypothesis test on a sample of boxes
    s = boxes.sample(min(20_000, len(boxes)), random_state=0)
    res = []
    for anchor in ("center", "topleft"):
        ll = np.array([pixel_to_latlon(r.px, r.py, r.tile_lat, r.tile_lon, anchor) for r in s.itertuples()])
        d, _ = nearest_m(ll[:, 0], ll[:, 1], a.lat.values, a.lon.values)
        res.append({"anchor": anchor, "median_dist_to_APAD_m": round(float(np.median(d)), 1),
                    "share_within_100m": round(float((d < 100).mean()), 3)})
    table(pd.DataFrame(res))
    best = min(res, key=lambda r: r["median_dist_to_APAD_m"])["anchor"]
    p(f"\n→ Tile names behave like the **{best}** of the tile. "
      + ("This matches the default used by script 01." if best == "center"
         else "Re-run the geo conversion with anchor='topleft'."))

    d, idx = nearest_m(a.lat.values, a.lon.values, kilns.lat.values, kilns.lon.values)
    p(f"\nAPAD kilns inside the SKDB footprint: {len(a):,}")
    p("\n| radius | APAD kilns with an SKDB kiln within radius |\n|---|---|")
    for r in (50, 100, 200, 500):
        p(f"| {r} m | {(d < r).mean():.1%} |")
    if "type" in a:
        m = pd.DataFrame({"apad": a["type"].map(map_apad_type).values,
                          "skdb": kilns["class"].values[idx], "d": d})
        m = m[(m.d < 100) & m.apad.notna()]
        if len(m):
            p(f"\nType agreement for pairs within 100 m: **{(m.apad == m.skdb).mean():.1%}** of {len(m):,} pairs\n")
            table(pd.crosstab(m.apad, m.skdb).reset_index().rename(columns={"apad": "APAD \\ SKDB"}))
    p("\nThese are nearest-neighbour previews only. The real matcher (next step) must enforce one-to-one "
      "matches, keep ambiguous cases separate and record provenance.")


def audit_worldpop():
    h("4. WorldPop")
    tifs = list((RAW / "worldpop").glob("*.tif"))
    if not tifs:
        p("_Not found - run scripts/03_download_worldpop.py_")
        return
    try:
        import rasterio
    except ImportError:
        p(f"Found {tifs[0].name} but rasterio is not installed.")
        return
    with rasterio.open(tifs[0]) as ds:
        p(f"`{tifs[0].name}`: CRS {ds.crs}, {ds.width}×{ds.height} px, res {ds.res[0]:.6f}°, "
          f"bounds {tuple(round(b, 3) for b in ds.bounds)}, nodata {ds.nodata}")
        total = 0.0
        for _, win in ds.block_windows(1):
            a = ds.read(1, window=win, masked=True)
            total += float(a.sum()) if a.count() else 0.0
        p(f"\nTotal population in raster: {total / 1e6:,.1f} million")


def audit_cpcb():
    h("5. CPCB / OpenAQ")
    lp = INTERIM / "cpcb_long.csv"
    if lp.exists():
        df = pd.read_csv(lp)
        st = df.drop_duplicates("station") if "station" in df else df
        p(f"data.gov.in snapshots: {len(df):,} rows, {len(st):,} stations, "
          f"{st[['latitude', 'longitude']].notna().all(axis=1).sum():,} with coordinates.")
        if "pollutant_id" in df:
            p("Pollutants: " + ", ".join(sorted(df.pollutant_id.astype(str).unique())))
        if "last_update" in df:
            p(f"Time span: {df.last_update.min()} → {df.last_update.max()} "
              f"({df.fetched_utc.nunique() if 'fetched_utc' in df else '?'} snapshots)")
    else:
        p("_No data.gov.in snapshots yet - run scripts/04_download_cpcb.py_")
    op = INTERIM / "openaq_daily.csv"
    if op.exists():
        df = pd.read_csv(op)
        p(f"\nOpenAQ daily: {len(df):,} rows, {df.sensor_id.nunique():,} sensors, "
          f"{df.date.min()} → {df.date.max()}, parameters {sorted(df.parameter.unique())}")


def main():
    if hasattr(sys.stdout, "reconfigure"):  # Windows consoles default to cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    lines.append("# GeoM-KIN dataset audit\n")
    boxes, kilns = audit_skdb()
    apad = load_apad()
    audit_anchor_and_match(boxes, kilns, apad)
    audit_worldpop()
    audit_cpcb()
    out = REPORTS / "audit.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("Audit written to %s", out)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
