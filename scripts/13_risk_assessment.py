"""GIS environmental assessment: per-kiln indicators, kiln clusters, hotspot grid, CPCB context.

Per kiln (Level 1)
  class probabilities   classifier predictions (or dataset labels, see config class_source)
  E_k  expected emissions = sum_c p(c) * EF_c   with EF_c = APAD median t/yr per technology (fuel scenario)
  P_k  WorldPop population within 1 / 2 / 5 km
  D_k  number of other kilns within density_radius_km
  CPCB nearest station + mean PM2.5 of stations within cpcb_context_km   (CONTEXT ONLY - never attributed)
  state (geoBoundaries ADM1, fetched once via its API), APAD schools/hospitals within 1 km where matched
Area (Level 2)
  clusters: kilns chained within cluster_eps_km, >= cluster_min_kilns
  grid cells (grid_deg): kiln count, expected emissions, population, exposure-weighted emissions,
                         Getis-Ord Gi* z-scores -> hotspot class (99/95/90 % confidence)

Outputs: data/processed/risk_inputs.csv, clusters.csv, hotspot_grid.csv, hotspot_grid.geojson,
         cpcb_stations.geojson, data/interim/emission_factors.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geomkin.common import INTERIM, PROCESSED, RAW, get_json, get_logger, download  # noqa: E402
from geomkin.geo import components, getis_ord_gi_star, local_xy, points_in_polygons  # noqa: E402
from geomkin.kilnlabels import CLASSES  # noqa: E402

log = get_logger("13_risk")
GB_API = "https://www.geoboundaries.org/api/current/gbOpen/IND/ADM1/"


def load_cfg(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def india_states() -> list[dict] | None:
    dest = RAW / "boundaries" / "IND_ADM1.geojson"
    if not dest.exists():
        try:
            meta = get_json(GB_API)
            url = meta.get("simplifiedGeometryGeoJSON") or meta.get("gjDownloadURL")
            download(url, dest)
        except Exception as e:
            log.warning("could not fetch India state boundaries (%s); state will come from APAD where matched", e)
            return None
    return json.loads(dest.read_text(encoding="utf-8"))["features"]


def class_probs(db: pd.DataFrame, cfg) -> pd.DataFrame:
    """p_CFCBK/p_FCBK/p_Zigzag per kiln + provenance."""
    P = pd.DataFrame(index=db.index)
    onehot = pd.get_dummies(db.label).reindex(columns=CLASSES, fill_value=0).astype(float)
    for c in CLASSES:
        P[f"p_{c}"] = onehot[c].to_numpy()
    P["class_prob_source"] = "label_" + db.label_source.fillna("none").str.lower()
    pred_path = PROCESSED / "predictions.csv"
    if cfg["class_source"] == "predicted" and pred_path.exists():
        pr = pd.read_csv(pred_path).set_index("kiln_id")
        hit = db.kiln_id.isin(pr.index).to_numpy()
        for c in CLASSES:
            P.loc[hit, f"p_{c}"] = pr.loc[db.kiln_id[hit], f"p_{c}"].to_numpy()
        for c in ("pred", "maxprob", "entropy", "mutual_info", "abstain", "ood", "in_train", "model"):
            if c in pr.columns:
                P[c] = np.nan
                P[c] = P[c].astype(object)
                P.loc[hit, c] = pr.loc[db.kiln_id[hit], c].to_numpy()
        P.loc[hit, "class_prob_source"] = "model"
        log.info("class probabilities from the classifier for %d / %d kilns", hit.sum(), len(db))
    elif cfg["class_source"] == "predicted":
        log.warning("predictions.csv not found - using dataset labels (run 12_train_classifier.py first)")
    return P


def emission_factors(db: pd.DataFrame, cfg) -> dict:
    pol, fuel = cfg["pollutant"], cfg["fuel_scenario"]
    cols = {"coal": [f"{pol}_t_yr_coal"], "biomass": [f"{pol}_t_yr_biomass"],
            "mean": [f"{pol}_t_yr_coal", f"{pol}_t_yr_biomass"]}[fuel]
    cols = [c for c in cols if c in db.columns]
    if not cols:
        sys.exit(f"No APAD column for {pol}/{fuel} in kiln_db.csv")
    v = db[cols].astype(float).mean(axis=1)
    ef, notes = {}, {}
    for c in CLASSES:
        s = v[db.apad_class == c].dropna()
        ef[c] = float(s.median()) if len(s) else None
    ov = (cfg.get("emission_factor_override") or {})
    for c in CLASSES:
        if ov.get(c) is not None:
            ef[c], notes[c] = float(ov[c]), "config override"
        elif ef[c] is None:
            ef[c], notes[c] = ef["FCBK"], "ASSUMPTION: APAD has no CFCBK class; FCBK value used"
        else:
            notes[c] = f"APAD median ({fuel} scenario)"
    out = {"pollutant": pol, "unit": "t/yr per kiln", "fuel_scenario": fuel, "ef": ef, "notes": notes,
           "cv": cfg["ef_cv"]}
    (INTERIM / "emission_factors.json").write_text(json.dumps(out, indent=2))
    log.info("emission factors (%s, %s): %s", pol, fuel, {k: round(x, 3) for k, x in ef.items()})
    return out


def cpcb_context(lat, lon, radius_km):
    p = INTERIM / "cpcb_long.csv"
    if not p.exists():
        return None, None
    df = pd.read_csv(p)
    pm = df[df.pollutant_id.astype(str).str.upper().str.replace(".", "", regex=False) == "PM25"].copy()
    pm["t"] = pd.to_datetime(pm.last_update, dayfirst=True, errors="coerce")
    pm = pm.sort_values("t").groupby("station").tail(1)
    pm = pm.dropna(subset=["latitude", "longitude"])
    st = pm[["station", "city", "state", "latitude", "longitude", "avg_value", "last_update"]].rename(
        columns={"avg_value": "pm25_latest"}).reset_index(drop=True)
    if st.empty:
        return None, None
    from scipy.spatial import cKDTree

    lat0 = float(np.mean(lat))
    tree = cKDTree(local_xy(st.latitude, st.longitude, lat0))
    kx = local_xy(lat, lon, lat0)
    d, i = tree.query(kx)
    near = tree.query_ball_point(kx, radius_km * 1000)
    mean_pm = [float(st.pm25_latest.iloc[n].mean()) if n else np.nan for n in near]
    ctx = pd.DataFrame({"cpcb_nearest_station": st.station.to_numpy()[i], "cpcb_nearest_km": d / 1000,
                        "cpcb_nearest_pm25": st.pm25_latest.to_numpy()[i],
                        f"cpcb_stations_within_{radius_km:g}km": [len(n) for n in near],
                        f"cpcb_mean_pm25_within_{radius_km:g}km": mean_pm})
    return ctx, st


def to_geojson_points(df, lat="lat", lon="lon"):
    feats = []
    for r in df.to_dict("records"):
        props = {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in r.items() if k not in (lat, lon)}
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r[lon], r[lat]]},
                      "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config" / "risk.yaml"))
    args = ap.parse_args()
    cfg = load_cfg(args.config)

    db = pd.read_csv(PROCESSED / "kiln_db.csv", low_memory=False)
    feats = india_states()
    if feats:
        db["state"] = points_in_polygons(db.lon, db.lat, feats, "shapeName")
        db["in_india"] = db.state.notna()
    else:
        db["state"] = db.get("apad_state")
        # fallback: India's bounding box (also catches some border areas of PK/NP/BD - re-run when online)
        db["in_india"] = db.lat.between(6.5, 35.7) & db.lon.between(68.1, 97.4)
        log.warning("state boundaries unavailable: India scope approximated by bounding box")
    if cfg["scope"] == "india":
        n0 = len(db)
        db = db[db.in_india].reset_index(drop=True)
        log.info("scope=india: %d of %d kilns", len(db), n0)
    P = class_probs(db, cfg)
    ef = emission_factors(db, cfg)
    pc = P[[f"p_{c}" for c in CLASSES]].to_numpy(float)
    efv = np.array([ef["ef"][c] for c in CLASSES])
    out = pd.concat([db, P], axis=1)
    out["E_expected"] = pc @ efv
    out["E_class_label"] = np.array(CLASSES)[pc.argmax(1)]

    # population
    tifs = sorted((RAW / "worldpop").glob("*.tif"))
    radii = cfg["radii_km"]
    if tifs:
        from geomkin.raster import pop_within

        log.info("population within %s km from %s ...", radii, tifs[0].name)
        pops = pop_within(tifs[0], out.lat, out.lon, radii)
        for j, r in enumerate(radii):
            out[f"pop_{r:g}km"] = pops[:, j]
    else:
        log.warning("no WorldPop raster - population indicators empty")
        for r in radii:
            out[f"pop_{r:g}km"] = np.nan
    out["P_exposure"] = out[f"pop_{cfg['exposure_radius_km']:g}km"]

    # density and clusters (over all kilns in scope)
    from scipy.spatial import cKDTree

    xy = local_xy(out.lat, out.lon)
    tree = cKDTree(xy)
    rd = cfg["density_radius_km"] * 1000
    out["D_density"] = tree.query_ball_point(xy, rd, return_length=True) - 1
    out["nearest_kiln_m"] = tree.query(xy, k=2)[0][:, 1]
    comp = components(len(out), tree.query_pairs(cfg["cluster_eps_km"] * 1000, output_type="ndarray"))
    size = pd.Series(comp).map(pd.Series(comp).value_counts())
    keep = size >= cfg["cluster_min_kilns"]
    cid = pd.Series(comp)[keep].rank(method="dense").astype(int)
    out["cluster_id"] = -1
    out.loc[keep.to_numpy(), "cluster_id"] = cid.to_numpy()
    out["cluster_size"] = np.where(out.cluster_id >= 0, size, 1)

    ctx, stations = cpcb_context(out.lat, out.lon, cfg["cpcb_context_km"])
    if ctx is not None:
        out = pd.concat([out, ctx], axis=1)
        (PROCESSED / "cpcb_stations.geojson").write_text(json.dumps(
            to_geojson_points(stations, "latitude", "longitude")), encoding="utf-8")


    # clusters
    cl = out[out.cluster_id >= 0].groupby("cluster_id").agg(
        n_kilns=("kiln_id", "size"), lat=("lat", "mean"), lon=("lon", "mean"), state=("state", "first"),
        E_total=("E_expected", "sum"), max_pop_2km=("pop_2km", "max") if "pop_2km" in out else ("lat", "size"),
        **{f"share_{c}": (f"p_{c}", "mean") for c in CLASSES}).reset_index()
    cl.to_csv(PROCESSED / "clusters.csv", index=False)

    # hotspot grid
    g = cfg["grid_deg"]
    s, w = np.floor(out.lat.min() / g) * g - g, np.floor(out.lon.min() / g) * g - g
    n_, e_ = np.ceil(out.lat.max() / g) * g + g, np.ceil(out.lon.max() / g) * g + g
    R, C = int(round((n_ - s) / g)), int(round((e_ - w) / g))
    rows = np.clip(((n_ - out.lat) / g).astype(int), 0, R - 1)
    cols = np.clip(((out.lon - w) / g).astype(int), 0, C - 1)
    burden = out.E_expected * out.P_exposure.fillna(0) / 1e3   # tonne-thousand-people
    grid = pd.DataFrame({"row": np.repeat(np.arange(R), C), "col": np.tile(np.arange(C), R)})
    agg = pd.DataFrame({"row": rows, "col": cols, "n": 1, "E": out.E_expected, "B": burden}).groupby(
        ["row", "col"]).sum().reset_index()
    grid = grid.merge(agg, on=["row", "col"], how="left").fillna(0)
    grid["population"] = np.nan
    if tifs:
        from geomkin.raster import grid_population_exact

        gp = grid_population_exact(tifs[0], s, w, n_, e_, g, R, C)
        grid["population"] = gp[grid.row.to_numpy(), grid.col.to_numpy()]
    # study area = cells with kilns plus a one-cell ring. Testing against the whole (mostly empty) country would
    # flag every kiln cell; inside the kiln belt, a hotspot means burden is concentrated relative to other kiln areas.
    kc = set(zip(grid.row[grid.n > 0], grid.col[grid.n > 0]))
    dom = np.array([any((r + dr, c + dc) in kc for dr in (-1, 0, 1) for dc in (-1, 0, 1))
                    for r, c in zip(grid.row, grid.col)])
    grid["in_study_area"] = dom
    gd = grid[dom]
    grid["z_burden"], grid["z_kilns"] = np.nan, np.nan
    grid.loc[dom, "z_burden"] = getis_ord_gi_star(gd.B.to_numpy(), gd.row.to_numpy(), gd.col.to_numpy())
    grid.loc[dom, "z_kilns"] = getis_ord_gi_star(gd.n.to_numpy(), gd.row.to_numpy(), gd.col.to_numpy())
    grid["hotspot"] = pd.cut(grid.z_burden, [-np.inf, 1.645, 1.96, 2.576, np.inf],
                             labels=["not significant", "hotspot 90%", "hotspot 95%", "hotspot 99%"]).astype(str)
    # Benjamini-Hochberg false-discovery-rate control over study-area cells (one-sided, hotspots only)
    from scipy.stats import norm

    pv = norm.sf(grid.loc[dom, "z_burden"].to_numpy())
    order = np.argsort(pv)
    q = np.empty_like(pv)
    q[order] = np.minimum.accumulate((pv[order] * len(pv) / np.arange(1, len(pv) + 1))[::-1])[::-1]
    grid["p_value"], grid["q_value_fdr"] = np.nan, np.nan
    grid.loc[dom, "p_value"], grid.loc[dom, "q_value_fdr"] = pv, np.minimum(q, 1)
    grid["hotspot_fdr05"] = grid.q_value_fdr < 0.05
    grid["south"], grid["west"] = n_ - (grid.row + 1) * g, w + grid.col * g
    grid = grid.rename(columns={"n": "n_kilns", "E": "E_total", "B": "exposure_weighted_E"})
    grid.to_csv(PROCESSED / "hotspot_grid.csv", index=False)
    cell = grid.set_index(["row", "col"])
    key = pd.MultiIndex.from_arrays([rows, cols])
    out["grid_z_burden"] = cell.z_burden.reindex(key).to_numpy()
    out["in_hotspot_fdr05"] = cell.hotspot_fdr05.reindex(key).fillna(False).to_numpy().astype(bool)
    out.to_csv(PROCESSED / "risk_inputs.csv", index=False)
    log.info("risk_inputs.csv: %d kilns", len(out))
    feats = []
    for r in grid[grid.n_kilns > 0].replace({np.nan: None}).to_dict("records"):
        s0, w0 = r["south"], r["west"]
        ring = [[w0, s0], [w0 + g, s0], [w0 + g, s0 + g], [w0, s0 + g], [w0, s0]]
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                      "properties": {k: r[k] for k in ("n_kilns", "E_total", "exposure_weighted_E", "population",
                                                        "z_burden", "z_kilns", "hotspot", "q_value_fdr", "hotspot_fdr05")}})
    (PROCESSED / "hotspot_grid.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                               default=float), encoding="utf-8")
    log.info("clusters: %d | kiln cells: %d (study area %d cells) | hotspots: %d at 95%% uncorrected, %d after FDR 5%%",
             len(cl), int((grid.n_kilns > 0).sum()), int(dom.sum()),
             int(grid.hotspot.isin(["hotspot 95%", "hotspot 99%"]).sum()), int(grid.hotspot_fdr05.sum()))


if __name__ == "__main__":
    main()
