"""Export pipeline outputs as compact static JSON for the GeoM-KIN web app (Lovable / React).

Copy the folder it writes into the web project's  public/data/  (see frontend/LOVABLE_PROMPTS.md).

Files
  kilns.json      columnar {field: [values...]} - one entry per kiln (fields listed in meta.json "kiln_fields")
  hotspots.json   GeoJSON grid cells (study area cells that contain kilns) with Gi* z, FDR flag, totals
  clusters.json   kiln clusters
  stations.json   CPCB stations with latest PM2.5 and timestamp (AMBIENT OBSERVATIONS - separate layer)
  meta.json       counts, generation time, data-source timestamps, emission factors, weights, policy thresholds,
                  Monte Carlo stability, model metrics (if trained), provenance legend, licences
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geomkin.common import INTERIM, PROCESSED, REPORTS, get_logger  # noqa: E402

log = get_logger("15_export")
CATS = ["Critical verification", "High priority inspection", "Verification required", "Moderate priority",
        "Routine monitoring (verify class)", "Routine monitoring"]
# short key -> (source column, kind, decimals)
FIELDS = {
    "id": ("kiln_id", "str", None), "lat": ("lat", "num", 6), "lon": ("lon", "num", 6),
    "state": ("state", "str", None), "source": ("source", "str", None), "match": ("match_status", "str", None),
    "label": ("label", "str", None), "labelSrc": ("label_source", "str", None),
    "apadType": ("apad_type", "str", None), "typeAgree": ("type_agreement", "str", None),
    "pCFCBK": ("p_CFCBK", "num", 3), "pFCBK": ("p_FCBK", "num", 3), "pZigzag": ("p_Zigzag", "num", 3),
    "probSrc": ("class_prob_source", "str", None), "pred": ("E_class_label", "str", None),
    "abstain": ("abstain", "bool", None), "ood": ("ood", "bool", None), "unc": ("uncertainty_level", "str", None),
    "U": ("uncertainty_U", "num", 3),
    "E": ("E_expected", "num", 3), "pop1": ("pop_1km", "num", 0), "pop2": ("pop_2km", "num", 0),
    "pop5": ("pop_5km", "num", 0), "D": ("D_density", "int", None), "nearestKilnM": ("nearest_kiln_m", "num", 0),
    "cluster": ("cluster_id", "int", None), "clusterSize": ("cluster_size", "int", None),
    "hotspot": ("in_hotspot_fdr05", "bool", None),
    "stn": ("cpcb_nearest_station", "str", None), "stnKm": ("cpcb_nearest_km", "num", 1),
    "stnPm25": ("cpcb_nearest_pm25", "num", 0),
    "apadEcoal": ("pm25_t_yr_coal", "num", 3), "apadEbio": ("pm25_t_yr_biomass", "num", 3),
    "apadPop1": ("apad_pop1km", "num", 0),
    "schools1km": ("apad_schools1km", "num", 0), "hosp1km": ("apad_hosp1km", "num", 0),
    "Rbase": ("R_base", "num", 4), "Rmean": ("R_mean", "num", 4), "Rlo": ("R_p05", "num", 4), "Rhi": ("R_p95", "num", 4),
    "Ptop": ("P_top", "num", 3), "risk": ("risk_level", "str", None), "cat": ("priority_category", "cat", None),
    "score": ("priority_score", "num", 4), "rank": ("priority_rank", "int", None), "why": ("reasons", "str", None),
}


def col(df: pd.DataFrame, src: str, kind: str, dec):
    if src not in df.columns:
        return [None] * len(df)
    s = df[src]
    if kind == "num":
        v = pd.to_numeric(s, errors="coerce").round(dec)
        return [None if pd.isna(x) else (int(x) if dec == 0 else float(x)) for x in v]
    if kind == "int":
        v = pd.to_numeric(s, errors="coerce")
        return [None if pd.isna(x) else int(x) for x in v]
    if kind == "bool":
        return [None if pd.isna(x) else str(x).lower() == "true" for x in s]
    if kind == "cat":
        return [CATS.index(x) if x in CATS else None for x in s]
    return [None if pd.isna(x) else str(x) for x in s]


def jdump(obj, path: Path):
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=float), encoding="utf-8")
    log.info("  %s  %.1f MB", path.name, path.stat().st_size / 1e6)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "frontend_data"))
    ap.add_argument("--no-reasons", action="store_true", help="drop the reasons text to shrink kilns.json")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = yaml.safe_load((ROOT / "config" / "risk.yaml").read_text(encoding="utf-8"))

    k = pd.read_csv(PROCESSED / "kiln_intelligence.csv", low_memory=False)
    fields = {f: v for f, v in FIELDS.items() if not (args.no_reasons and f == "why")}
    jdump({f: col(k, *v) for f, v in fields.items()}, out / "kilns.json")

    g = pd.read_csv(PROCESSED / "hotspot_grid.csv")
    g = g[(g.n_kilns > 0)]
    step = cfg["grid_deg"]
    feats = []
    for r in g.to_dict("records"):
        s0, w0 = round(r["south"], 4), round(r["west"], 4)
        feats.append({"type": "Feature",
                      "geometry": {"type": "Polygon", "coordinates": [[[w0, s0], [w0 + step, s0], [w0 + step, s0 + step],
                                                                       [w0, s0 + step], [w0, s0]]]},
                      "properties": {"nKilns": int(r["n_kilns"]), "E": round(float(r["E_total"]), 2),
                                     "burden": round(float(r["exposure_weighted_E"]), 2),
                                     "population": None if pd.isna(r.get("population")) else int(r["population"]),
                                     "z": None if pd.isna(r.get("z_burden")) else round(float(r["z_burden"]), 2),
                                     "q": None if pd.isna(r.get("q_value_fdr")) else round(float(r["q_value_fdr"]), 4),
                                     "hotspot": bool(r.get("hotspot_fdr05", False) is True or str(r.get("hotspot_fdr05")).lower() == "true")}})
    jdump({"type": "FeatureCollection", "features": feats}, out / "hotspots.json")

    cl = pd.read_csv(PROCESSED / "clusters.csv") if (PROCESSED / "clusters.csv").exists() else pd.DataFrame()
    jdump(json.loads(cl.round(4).to_json(orient="records")), out / "clusters.json")

    from geomkin.cpcb import build_stations

    st_out, cpcb_time = build_stations(INTERIM / "cpcb_long.csv")
    jdump(st_out, out / "stations.json")

    def rjson(p):
        p = Path(p)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    mc = rjson(REPORTS / "monte_carlo.json") or {}
    ef = rjson(INTERIM / "emission_factors.json")
    clf = {p.stem: rjson(p) for p in sorted((PROCESSED / "classifier" / "results").glob("*.json"))} \
        if (PROCESSED / "classifier" / "results").exists() else {}
    meta = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {"kilns": int(len(k)), "byCategory": {c: int((k.priority_category == c).sum()) for c in CATS},
                   "hotspotCells": int(sum(f["properties"]["hotspot"] for f in feats)), "clusters": int(len(cl)),
                   "stations": len(st_out)},
        "categories": CATS,
        "kilnFields": {f: v[0] for f, v in fields.items()},
        "emissionFactors": ef, "fuelScenario": (ef or {}).get("fuel_scenario"), "weights": cfg["weights"], "policy": cfg["priority"],
        "topFraction": cfg["mc"]["top_fraction"], "exposureRadiusKm": cfg["exposure_radius_km"],
        "densityRadiusKm": cfg["density_radius_km"], "monteCarlo": mc.get("stability"),
        "classProbabilitySource": k.get("class_prob_source", pd.Series(dtype=str)).value_counts().to_dict(),
        "dataTimestamps": {"cpcbLatestReading": cpcb_time, "worldpop": "WorldPop Global2 R2024A, 2024, 100 m constrained",
                           "apad": "APAD IGP brick kilns India (corrected)", "sentinelkilndb": "SentinelKilnDB (NeurIPS 2025)"},
        "models": {"classifier": clf or None, "detection": rjson(REPORTS / "detection_test.json")},
        "provenance": {
            "observed": "Measured by an instrument (CPCB ambient monitors). Not attributable to any single kiln.",
            "inventory": "Taken from an inventory (APAD) - estimates, not measurements.",
            "model": "Produced by GeoM-KIN models (technology probabilities, risk, priority).",
            "scenario": "Hypothetical - produced by the simulator from user assumptions. Not a forecast."},
        "disclaimer": "GeoM-KIN ranks kilns for further investigation. It does not establish that any kiln violates "
                      "regulations or caused a measured pollution level.",
        "licences": "SentinelKilnDB CC BY-NC 4.0; APAD CC BY 4.0; WorldPop CC BY 4.0; CPCB GODL-India; "
                    "geoBoundaries CC BY 4.0; Sentinel-2 Copernicus",
    }
    jdump(meta, out / "meta.json")

    # simplified India state outlines for the app's vector basemap (works where map tiles are blocked)
    from geomkin.common import RAW

    bp = RAW / "boundaries" / "IND_ADM1.geojson"
    if bp.exists():
        src = json.loads(bp.read_text(encoding="utf-8"))
        feats_out = []
        for f in src["features"]:
            g = f["geometry"]
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            rings = []
            for poly in polys:
                ring = poly[0]
                step = max(1, len(ring) // 400)  # keep at most ~400 vertices per ring
                r = [[round(x, 3), round(y, 3)] for x, y in ring[::step]]
                if len(r) >= 4:
                    rings.append(r)
            if rings:
                feats_out.append({"name": f["properties"].get("shapeName"), "rings": rings})
        jdump(feats_out, out / "states.json")
    else:
        log.warning("no state boundaries found (run 13 once while online) - the app will draw kilns without outlines")
    log.info("Copy %s into your web project's public/data/ folder", out)


if __name__ == "__main__":
    main()
