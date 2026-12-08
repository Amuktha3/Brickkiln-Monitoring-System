"""Calibrate SentinelKilnDB pixel -> ground scale using kilns that appear in two overlapping tiles.

Why: script 01 assumes every pixel is exactly 10 m x 10 m on the ground. If the tiles were cut in
Web Mercator or in fixed-degree pixels, the true ground size is ~10*cos(lat) m, i.e. 9.1 m at 25N.
A wrong scale puts kilns near tile edges tens of metres off, so copies of one kiln in neighbouring
tiles do not merge (too many "unique" kilns) and APAD matches at 50 m are lost.

How: a kiln seen in tiles A and B satisfies  centre_A + s*offset_A = centre_B + s*offset_B, so
     (centre_A - centre_B) = s * (offset_B - offset_A)   -> least-squares for s, east and north separately.
The fit is repeated per latitude band to tell the candidate models apart:
     flat 10 m (s = 10)  |  Web Mercator (s_e = s_n = 10 cos lat)  |  degree pixels (s_e = 10 cos lat, s_n = 10)

  python scripts/07_calibrate_tile_geometry.py            # report only
  python scripts/07_calibrate_tile_geometry.py --apply    # rewrite lat/lon in skdb_kilns.csv (backup kept)
Then rerun scripts/06_audit_datasets.py.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, REPORTS, get_logger  # noqa: E402
from geomkin.kilnlabels import M_PER_DEG_LAT, TILE_PX  # noqa: E402

log = get_logger("07_calibrate")


def candidate_pairs(b: pd.DataFrame, radius_m: float) -> np.ndarray:
    from scipy.spatial import cKDTree

    lat0 = b.lat_approx.mean()
    xy = np.c_[np.radians(b.lon_approx) * 6_371_000 * np.cos(np.radians(lat0)),
               np.radians(b.lat_approx) * 6_371_000]
    pairs = cKDTree(xy).query_pairs(radius_m, output_type="ndarray")
    img, cls = b.image_name.values, b["class"].values
    keep = (img[pairs[:, 0]] != img[pairs[:, 1]]) & (cls[pairs[:, 0]] == cls[pairs[:, 1]])
    return pairs[keep]


def pair_terms(b: pd.DataFrame, pairs: np.ndarray):
    i, j = pairs[:, 0], pairs[:, 1]
    lat = (b.tile_lat.values[i] + b.tile_lat.values[j]) / 2
    dce = (b.tile_lon.values[i] - b.tile_lon.values[j]) * M_PER_DEG_LAT * np.cos(np.radians(lat))
    dcn = (b.tile_lat.values[i] - b.tile_lat.values[j]) * M_PER_DEG_LAT
    dde = b.px.values[j] - b.px.values[i]          # east pixel offset difference
    ddn = b.py.values[i] - b.py.values[j]          # north = -row
    return lat, dce, dcn, dde, ddn


def robust_scale(dc, dd, iters=5):
    """Least squares through the origin with MAD outlier rejection; ignores pairs with tiny offsets."""
    m = np.abs(dd) > 8
    s = np.nan
    for _ in range(iters):
        if m.sum() < 20:
            return np.nan, int(m.sum())
        s = float((dc[m] * dd[m]).sum() / (dd[m] ** 2).sum())
        r = dc - s * dd
        mad = np.median(np.abs(r[m])) + 1e-9
        m = (np.abs(dd) > 8) & (np.abs(r) < 4 * 1.4826 * mad)
    return s, int(m.sum())


def to_latlon(b: pd.DataFrame, model: str, k: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    lat0, lon0 = b.tile_lat.values, b.tile_lon.values
    c = np.cos(np.radians(lat0))
    de_px, dn_px = b.px.values - TILE_PX / 2, TILE_PX / 2 - b.py.values
    se, sn = {"flat10": (10.0, 10.0), "mercator": (10 * c, 10 * c), "degree": (10 * c, 10.0),
              "degree_fit": (k * c, k)}[model]
    lat = lat0 + dn_px * sn / M_PER_DEG_LAT
    lon = lon0 + de_px * se / (M_PER_DEG_LAT * c)
    return lat, lon


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--radius", type=float, default=250, help="max separation for candidate duplicate pairs (m)")
    ap.add_argument("--apply", action="store_true", help="rewrite lat/lon in skdb_kilns.csv with the best model")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    path = INTERIM / "skdb_kilns.csv"
    b = pd.read_csv(path)
    pairs = candidate_pairs(b, args.radius)
    lat, dce, dcn, dde, ddn = pair_terms(b, pairs)
    log.info("%d boxes, %d cross-tile same-class pairs within %.0f m", len(b), len(pairs), args.radius)

    rows = []
    bands = np.arange(np.floor(lat.min()), np.ceil(lat.max()) + 2, 2)
    for lo, hi in zip(bands[:-1], bands[1:]):
        m = (lat >= lo) & (lat < hi)
        se, ne_ = robust_scale(dce[m], dde[m])
        sn, nn = robust_scale(dcn[m], ddn[m])
        if np.isnan(se) and np.isnan(sn):
            continue
        c = np.cos(np.radians((lo + hi) / 2))
        rows.append({"lat_band": f"{lo:.0f}-{hi:.0f}", "pairs_e": ne_, "fit_east_m_per_px": round(se, 3),
                     "fit_north_m_per_px": round(sn, 3), "mercator_predicts": round(10 * c, 3), "flat_predicts": 10.0})
    tab = pd.DataFrame(rows)

    se_all, _ = robust_scale(dce, dde)
    sn_all, _ = robust_scale(dcn, ddn)
    c_all = np.cos(np.radians(lat))
    # normalised: s/(10 cos lat) == 1 under Mercator for both axes
    ke, _ = robust_scale(dce, dde * 10 * c_all)
    kn, _ = robust_scale(dcn, ddn * 10 * c_all)

    # score each model by the residual of duplicate pairs and by the resulting unique-kiln count
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    scores = []
    k_fit = float(sn_all)  # fitted north metres per pixel = pixel size in degrees * 111,320
    for model in ("flat10", "mercator", "degree", "degree_fit"):
        la, lo = to_latlon(b, model, k_fit)
        i, j = pairs[:, 0], pairs[:, 1]
        d = np.hypot((lo[i] - lo[j]) * M_PER_DEG_LAT * np.cos(np.radians(la[i])), (la[i] - la[j]) * M_PER_DEG_LAT)
        lat0 = la.mean()
        xy = np.c_[np.radians(lo) * 6_371_000 * np.cos(np.radians(lat0)), np.radians(la) * 6_371_000]
        pr = cKDTree(xy).query_pairs(40, output_type="ndarray")
        n = len(b)
        g = coo_matrix((np.ones(len(pr)), (pr[:, 0], pr[:, 1])), shape=(n, n))
        uniq = connected_components(g, directed=False)[0]
        scores.append({"model": model, "median_dup_pair_dist_m": round(float(np.median(d)), 1),
                       "share_dup_pairs_within_20m": round(float((d < 20).mean()), 3),
                       "unique_kilns_40m": int(uniq)})
    sc = pd.DataFrame(scores)
    best = sc.sort_values("median_dup_pair_dist_m").iloc[0]["model"]

    out = ["# Tile geometry calibration\n",
           f"Cross-tile duplicate pairs used: {len(pairs):,}\n",
           f"Global fit: east {se_all:.3f} m/px, north {sn_all:.3f} m/px; "
           f"as a fraction of 10·cos(lat): east {ke:.3f}, north {kn:.3f} (1.000 = Web Mercator)\n",
           "## Fit by latitude band\n", tab.to_string(index=False), "\n",
           "## Candidate models\n", sc.to_string(index=False), "\n",
           f"**Best model: {best}** (published unique kilns: 62,671)\n"]
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "tile_geometry.md").write_text("\n".join(out), encoding="utf-8")
    (INTERIM / "tile_geometry.json").write_text(json.dumps(
        {"best_model": best, "pixel_deg": k_fit / M_PER_DEG_LAT, "east_m_per_px": se_all, "north_m_per_px": sn_all,
         "east_frac_of_mercator": ke, "north_frac_of_mercator": kn}, indent=2))
    print("\n".join(out))

    if args.apply:
        backup = path.with_name("skdb_kilns_flat10_backup.csv")
        if not backup.exists():
            shutil.copy(path, backup)
        la, lo = to_latlon(b, best, k_fit)
        b["lat_approx"], b["lon_approx"] = np.round(la, 7), np.round(lo, 7)
        b["geo_model"] = best
        b.to_csv(path, index=False)
        log.info("Rewrote %s with model '%s' (backup: %s). Now rerun 06_audit_datasets.py", path.name, best, backup.name)


if __name__ == "__main__":
    main()
