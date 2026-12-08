"""Build the consolidated kiln database: SentinelKilnDB unique kilns <-> APAD inventory (one-to-one).

Steps
  1. merge SKDB boxes from overlapping tiles into unique kilns (40 m, calibrated degree geometry)
  2. load APAD corrected India inventory; join coal + biomass emission scenarios on id;
     attach schools/hospitals/pop within 1 km from the APAD archive by coordinate
  3. candidate pairs within --max-dist; greedy one-to-one by ascending distance
  4. a pair is AMBIGUOUS if either side has another candidate within --ambig-margin of the best distance;
     ambiguous pairs keep the candidate id but do NOT receive APAD attributes
  5. type check: APAD has no CFCBK class, so APAD FCBK vs SKDB CFCBK counts as 'compatible'

Outputs
  data/interim/skdb_boxes_with_kiln.csv   every box with its kiln_id (used by the split + classifier)
  data/interim/skdb_kilns_unique.csv
  data/processed/kiln_db.csv              one row per physical kiln (SKDB, SKDB+APAD, or APAD-only)
  data/reports/matching.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, RAW, REPORTS, get_logger  # noqa: E402
from geomkin.geo import dedup_boxes, local_xy  # noqa: E402

log = get_logger("08_kiln_db")
APAD_TO_SKDB = {"FCBK": "FCBK", "ZZ": "Zigzag", "ZIGZAG": "Zigzag", "CFCBK": "CFCBK"}
COMPATIBLE = {("FCBK", "FCBK"), ("FCBK", "CFCBK"), ("Zigzag", "Zigzag"), ("CFCBK", "CFCBK")}
EMIS = ["capacity_tonnes", "emfpm10", "pm10_t_yr", "emfpm25", "pm25_t_yr", "emfso2", "so2_t_yr", "emfnox", "nox_t_yr"]


def find_one(pattern_parts: list[str]) -> Path | None:
    for p in sorted((RAW / "apad").rglob("*.csv")):
        s = str(p).lower().replace("\\", "/")
        if all(part in s for part in pattern_parts):
            return p
    return None


def load_apad() -> pd.DataFrame:
    coal = find_one(["/corrected/", "ind_coal"])
    bio = find_one(["/corrected/", "ind_biomass"])
    if coal is None:
        sys.exit("APAD corrected India coal CSV not found - run scripts/02_download_apad.py")
    a = pd.read_csv(coal, low_memory=False)
    a.columns = [c.strip().lower() for c in a.columns]
    a = a.rename(columns={c: f"{c}_coal" for c in EMIS if c in a.columns})
    if bio is not None:
        b = pd.read_csv(bio, low_memory=False)
        b.columns = [c.strip().lower() for c in b.columns]
        b = b[["id", *[c for c in EMIS if c in b.columns]]].rename(columns={c: f"{c}_biomass" for c in EMIS})
        a = a.merge(b, on="id", how="left")
    a["apad_class"] = a["type"].astype(str).str.upper().str.strip().map(APAD_TO_SKDB)
    log.info("APAD corrected: %d kilns from %s", len(a), coal.name)

    arch = find_one(["/archive/", "igp_ind-main.csv"])
    if arch is not None:
        x = pd.read_csv(arch, low_memory=False)
        x.columns = [c.strip().lower() for c in x.columns]
        keep = [c for c in ("schools1km", "hosp1km", "pop1km") if c in x.columns]
        if keep:
            from scipy.spatial import cKDTree

            lat0 = a.lat.mean()
            d, i = cKDTree(local_xy(x.lat, x.lon, lat0)).query(local_xy(a.lat, a.lon, lat0))
            for c in keep:
                a[f"apad_{c}"] = np.where(d < 5, x[c].to_numpy()[i], np.nan)
            log.info("Attached %s from archive for %d kilns (coordinate match < 5 m)", keep, int((d < 5).sum()))
    return a


def match(sk: pd.DataFrame, ap: pd.DataFrame, max_d: float, margin: float) -> pd.DataFrame:
    from scipy.spatial import cKDTree

    lat0 = float(np.mean(np.r_[sk.lat, ap.lat]))
    xs, xa = local_xy(sk.lat, sk.lon, lat0), local_xy(ap.lat, ap.lon, lat0)
    ts, ta = cKDTree(xs), cKDTree(xa)
    cand = ta.query_ball_point(xs, max_d)
    rows = [(i, j, float(np.hypot(*(xs[i] - xa[j])))) for i, js in enumerate(cand) for j in js]
    if not rows:
        return pd.DataFrame(columns=["si", "ai", "dist", "ambiguous"])
    c = pd.DataFrame(rows, columns=["si", "ai", "dist"]).sort_values("dist")
    used_s, used_a, out = set(), set(), []
    for r in c.itertuples(index=False):
        if r.si in used_s or r.ai in used_a:
            continue
        used_s.add(r.si)
        used_a.add(r.ai)
        out.append((r.si, r.ai, r.dist))
    m = pd.DataFrame(out, columns=["si", "ai", "dist"])
    # second-best distances on each side (k=2 nearest)
    d_s, _ = ta.query(xs[m.si.values], k=2)
    d_a, _ = ts.query(xa[m.ai.values], k=2)
    second = np.minimum(d_s[:, 1] if d_s.ndim == 2 else np.inf, d_a[:, 1] if d_a.ndim == 2 else np.inf)
    m["second_dist"] = second
    m["ambiguous"] = (second - m.dist) < margin
    return m


def main() -> None:
    ap_ = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap_.add_argument("--dedup-radius", type=float, default=40)
    ap_.add_argument("--max-dist", type=float, default=100, help="max SKDB-APAD distance for a match (m)")
    ap_.add_argument("--good-dist", type=float, default=50, help="matches beyond this are 'matched_far'")
    ap_.add_argument("--ambig-margin", type=float, default=15,
                     help="ambiguous if a competing candidate is within this many metres of the best")
    args = ap_.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    boxes = pd.read_csv(INTERIM / "skdb_kilns.csv")
    if "geo_model" not in boxes.columns:
        log.warning("skdb_kilns.csv has no geo_model column - run 07_calibrate_tile_geometry.py --apply first "
                    "(or re-run 01, which now uses the calibrated geometry by default)")
    boxes, sk = dedup_boxes(boxes, args.dedup_radius)
    boxes.to_csv(INTERIM / "skdb_boxes_with_kiln.csv", index=False)
    sk.to_csv(INTERIM / "skdb_kilns_unique.csv", index=False)
    log.info("SKDB: %d boxes -> %d unique kilns", len(boxes), len(sk))

    ap = load_apad()
    m = match(sk, ap, args.max_dist, args.ambig_margin)

    db = sk.rename(columns={"kiln_id": "skdb_kiln_id", "class": "skdb_class", "splits": "skdb_splits"}).copy()
    db.insert(0, "kiln_id", db.skdb_kiln_id)
    db["source"] = "SKDB"
    for c in ("apad_id", "apad_type", "apad_class", "apad_lat", "apad_lon", "match_dist_m", "match_status",
              "type_agreement"):
        db[c] = np.nan
    db["match_status"] = "unmatched"
    db = db.astype({"apad_id": object, "apad_type": object, "apad_class": object, "match_status": object,
                    "type_agreement": object})

    attr_cols = [c for c in ap.columns if c.endswith(("_coal", "_biomass")) or c.startswith("apad_")
                 and c != "apad_class"] + ["state"]
    attr_cols = [c for c in dict.fromkeys(attr_cols) if c in ap.columns]
    for c in attr_cols:
        db["apad_state" if c == "state" else c] = pd.Series(np.nan, index=db.index, dtype=object)

    si, ai = m.si.to_numpy(), m.ai.to_numpy()
    db.loc[si, "apad_id"] = ap.id.to_numpy()[ai].astype(str)
    db.loc[si, "apad_type"] = ap["type"].to_numpy()[ai]
    db.loc[si, "apad_class"] = ap.apad_class.to_numpy()[ai]
    db.loc[si, "apad_lat"] = ap.lat.to_numpy()[ai]
    db.loc[si, "apad_lon"] = ap.lon.to_numpy()[ai]
    db.loc[si, "match_dist_m"] = m.dist.round(1).to_numpy()
    status = np.where(m.ambiguous, "ambiguous", np.where(m.dist <= args.good_dist, "matched", "matched_far"))
    db.loc[si, "match_status"] = status
    agree = [("agree" if s == a else "compatible") if (a, s) in COMPATIBLE else "disagree"
             for s, a in zip(db.loc[si, "skdb_class"], db.loc[si, "apad_class"])]
    db.loc[si, "type_agreement"] = agree
    ok = status != "ambiguous"
    for c in attr_cols:
        db.loc[si[ok], "apad_state" if c == "state" else c] = ap[c].to_numpy()[ai[ok]]
    db.loc[si[ok], "source"] = "SKDB+APAD"

    # APAD kilns with no SKDB partner (or only an ambiguous one) become their own rows
    used = set(ai)
    rest = ap[~ap.index.isin(used)].copy()
    apo = pd.DataFrame({
        "kiln_id": "AP" + rest.id.astype(str), "lat": rest.lat, "lon": rest.lon, "source": "APAD",
        "apad_id": rest.id.astype(str), "apad_type": rest["type"], "apad_class": rest.apad_class,
        "apad_lat": rest.lat, "apad_lon": rest.lon, "match_status": "apad_only",
    })
    for c in attr_cols:
        apo["apad_state" if c == "state" else c] = rest[c].to_numpy()
    db = pd.concat([db, apo], ignore_index=True)
    # label used downstream: SKDB label when present, else APAD class (flagged)
    db["label"] = db.skdb_class.fillna(db.apad_class)
    db["label_source"] = np.where(db.skdb_class.notna(), "SKDB", "APAD")
    PROCESSED.mkdir(parents=True, exist_ok=True)
    db.to_csv(PROCESSED / "kiln_db.csv", index=False)

    # ---------------- report
    L = ["# SKDB <-> APAD matching\n",
         f"SKDB unique kilns: {len(sk):,} | APAD corrected kilns: {len(ap):,} | candidate radius {args.max_dist:.0f} m\n",
         "## Match status (SKDB side)\n", db[db.source != "APAD"].match_status.value_counts().to_string(), "\n",
         f"APAD-only kilns (no unambiguous SKDB partner): {len(apo):,}\n",
         f"APAD kilns matched one-to-one: {int(ok.sum()):,} of {len(ap):,} ({ok.sum() / len(ap):.1%})\n",
         "## Match distance (unambiguous)\n",
         m.loc[~m.ambiguous, "dist"].describe(percentiles=[.5, .9, .95]).round(1).to_string(), "\n",
         "## Type agreement (unambiguous matches)\n",
         pd.crosstab(db.loc[si[ok], "apad_type"], db.loc[si[ok], "skdb_class"]).to_string(), "\n",
         db.loc[si[ok], "type_agreement"].value_counts().to_string(), "\n",
         "`compatible` = APAD FCBK vs SKDB CFCBK (APAD has no CFCBK class). `disagree` cases are candidates "
         "for technology conversion or label error - check them in the time series.\n"]
    (REPORTS / "matching.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    log.info("kiln_db.csv: %d rows -> %s", len(db), PROCESSED / "kiln_db.csv")


if __name__ == "__main__":
    main()
