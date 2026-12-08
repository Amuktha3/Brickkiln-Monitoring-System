"""Monte Carlo risk propagation and individual kiln inspection prioritisation.

Each simulation draws
  technology        c_k ~ Categorical(calibrated class probabilities)          (classification uncertainty)
  emission factor   EF_c * S * G_c * K_k: S ~ LN(ef_cv) shared by all technologies (absolute level - changes the
                    tonnes, not the ranking), G_c ~ LN(ef_relative_cv[c]) per technology (uncertainty in the
                    technology ratio, e.g. how much cleaner Zigzag is than FCBK),
                    K_k ~ LN(ef_kiln_cv) per kiln - default 0, because APAD carries no kiln-specific information
                    and independent per-kiln noise would only shuffle kilns of the same type at random
  population        P_k * LN(pop_cv)                                           (WorldPop uncertainty)
  weights           Dirichlet(concentration * w)                               (weighting uncertainty)
then R_k = w_E*rank(E) + w_P*rank(P) + w_D*rank(D) with percentile ranks within the simulation.

Per kiln: R_mean, R_sd, R_p05/R_p95, P_top = P(kiln in the top fraction), rank median and 90% interval.
Ranking stability: mean Spearman correlation with the deterministic ranking and mean top-set overlap.

Inspection policy (two separate scores, as in the project design - uncertainty is never treated as pollution)
  risk level        high P_top >= high_prob | moderate >= moderate_prob | low
  uncertainty level high if model abstained, out-of-distribution, or normalised entropy > uncertain_entropy
  category          high+high Critical verification | high+low High priority inspection |
                    moderate+high Verification required | moderate+low Moderate priority |
                    low+high Routine monitoring (verify class) | low+low Routine monitoring
  priority score    P_top + lambda * U * R_mean   (uncertainty raises priority only in proportion to risk)

Outputs: data/processed/kiln_intelligence.csv/.geojson, inspection_ranking.csv, clusters.csv (enriched),
         data/reports/monte_carlo.json, data/reports/priority_summary.md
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

from geomkin.common import INTERIM, PROCESSED, REPORTS, get_logger  # noqa: E402
from geomkin.kilnlabels import CLASSES  # noqa: E402

log = get_logger("14_mc")
ORDER = ["Critical verification", "High priority inspection", "Verification required", "Moderate priority",
         "Routine monitoring (verify class)", "Routine monitoring"]


def prank(x: np.ndarray) -> np.ndarray:
    """Percentile rank in (0,1]; ties get the same (max) rank; NaN -> 0."""
    x = np.where(np.isnan(x), -np.inf, x)
    sx = np.sort(x)
    return np.searchsorted(sx, x, side="right").astype(float) / len(x)


def lognormal(rng, cv, size):
    s = np.sqrt(np.log(1 + np.asarray(cv, float) ** 2))
    return rng.lognormal(-s ** 2 / 2, s, size)  # mean 1


def simulate(df: pd.DataFrame, ef: dict, cfg: dict):
    mc = cfg["mc"]
    rng = np.random.default_rng(mc["seed"])
    N, S = len(df), int(mc["n_sims"])
    p = df[[f"p_{c}" for c in CLASSES]].to_numpy(float)
    p = p / p.sum(1, keepdims=True)
    cum = p.cumsum(1)
    efv = np.array([ef["ef"][c] for c in CLASSES])
    cv = np.array([ef["cv"][c] for c in CLASSES])
    cv_shared = float(np.mean(cv))
    rel = mc.get("ef_relative_cv") or {}
    cv_rel = np.array([float(rel.get(c, 0.1)) for c in CLASSES])
    kiln_cv = float(mc.get("ef_kiln_cv", 0.0))
    P = df.P_exposure.fillna(0).to_numpy(float)
    rD = prank(df.D_density.to_numpy(float))
    w0 = np.array([cfg["weights"][k] for k in ("emissions", "exposure", "density")], float)
    w0 = w0 / w0.sum()
    top_n = max(int(round(mc["top_fraction"] * N)), 1)

    # deterministic base case
    E_base = p @ efv
    R_base = w0[0] * prank(E_base) + w0[1] * prank(P) + w0[2] * rD
    base_rank = np.argsort(np.argsort(-R_base))
    base_top = set(np.argsort(-R_base)[:top_n])

    Rm = np.zeros(N)
    Rs = np.zeros(N)
    top = np.zeros(N)
    store = np.zeros((S, N), np.float32) if N * S <= 3e8 else None
    ranks = np.zeros((S, N), np.int32) if N * S <= 3e8 else None
    spear, overlap = [], []
    for s in range(S):
        c = (rng.random(N)[:, None] > cum).sum(1).clip(0, 2)
        S_shared = lognormal(rng, cv_shared, 1)[0]
        G = lognormal(rng, cv_rel, 3)
        K = lognormal(rng, kiln_cv, N) if kiln_cv > 0 else 1.0
        E = efv[c] * S_shared * G[c] * K
        Ps = P * lognormal(rng, mc["pop_cv"], N)
        w = rng.dirichlet(w0 * mc["weight_concentration"])
        R = w[0] * prank(E) + w[1] * prank(Ps) + w[2] * rD
        Rm += R
        Rs += R * R
        rk = np.argsort(np.argsort(-R))
        top += rk < top_n
        if store is not None:
            store[s], ranks[s] = R, rk
        spear.append(np.corrcoef(rk, base_rank)[0, 1])
        overlap.append(len(base_top & set(np.where(rk < top_n)[0])) / top_n)
        if (s + 1) % max(S // 10, 1) == 0:
            log.info("  simulation %d/%d", s + 1, S)
    Rm /= S
    sd = np.sqrt(np.maximum(Rs / S - Rm ** 2, 0))
    res = pd.DataFrame({"R_base": R_base, "R_mean": Rm, "R_sd": sd, "P_top": top / S,
                        "rank_base": base_rank + 1}, index=df.index)
    if store is not None:
        res["R_p05"], res["R_p95"] = np.quantile(store, 0.05, 0), np.quantile(store, 0.95, 0)
        res["rank_median"] = np.median(ranks, 0) + 1
        res["rank_p05"], res["rank_p95"] = np.quantile(ranks, 0.05, 0) + 1, np.quantile(ranks, 0.95, 0) + 1
    stab = {"n_sims": S, "n_kilns": N, "top_n": top_n, "mean_spearman_vs_base": float(np.mean(spear)),
            "p05_spearman": float(np.quantile(spear, 0.05)), "mean_top_set_overlap": float(np.mean(overlap)),
            "kilns_always_top": int((top == S).sum()), "kilns_ever_top": int((top > 0).sum()),
            "weights_base": dict(zip(("emissions", "exposure", "density"), w0.round(4).tolist()))}
    return res, stab


def policy(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    pc = cfg["priority"]
    Hn = (df.get("entropy", pd.Series(np.nan, index=df.index)).astype(float) / np.log(3)).fillna(0)
    abst = df.get("abstain", pd.Series(False, index=df.index)).fillna(False).astype(str).str.lower().eq("true")
    ood = df.get("ood", pd.Series(False, index=df.index)).fillna(False).astype(str).str.lower().eq("true")
    U = np.clip(Hn + 0.5 * abst + 0.5 * ood, 0, 1)
    unc = np.where(abst | ood | (Hn > pc["uncertain_entropy"]), "high", "low")
    risk = np.where(df.P_top >= pc["high_prob"], "high", np.where(df.P_top >= pc["moderate_prob"], "moderate", "low"))
    cat = {("high", "high"): ORDER[0], ("high", "low"): ORDER[1], ("moderate", "high"): ORDER[2],
           ("moderate", "low"): ORDER[3], ("low", "high"): ORDER[4], ("low", "low"): ORDER[5]}
    out = pd.DataFrame({"uncertainty_U": U, "uncertainty_level": unc, "risk_level": risk,
                        "priority_category": [cat[(r, u)] for r, u in zip(risk, unc)]}, index=df.index)
    out["priority_score"] = df.P_top + pc["lambda_uncertainty"] * U * df.R_mean
    out["_order"] = out.priority_category.map({c: i for i, c in enumerate(ORDER)})
    rank = out.sort_values(["_order", "priority_score"], ascending=[True, False]).index
    out.loc[rank, "priority_rank"] = np.arange(1, len(out) + 1)
    return out.drop(columns="_order")


def reasons(df: pd.DataFrame, cfg: dict, ef: dict) -> list[str]:
    rP = df.P_exposure.rank(pct=True)
    rD = df.D_density.rank(pct=True)
    r_km = cfg["exposure_radius_km"]
    out = []
    for i, k in df.iterrows():
        why = []
        if k.risk_level != "low":
            why.append(f"in the top {cfg['mc']['top_fraction']:.0%} in {k.P_top:.0%} of simulations")
        if pd.notna(k.P_exposure) and rP[i] >= 0.8:
            why.append(f"{k.P_exposure:,.0f} people within {r_km:g} km (top {100 - 100 * rP[i]:.0f}%)")
        if rD[i] >= 0.8 or k.get("cluster_size", 1) >= 10:
            why.append(f"{int(k.D_density)} other kilns within {cfg['density_radius_km']:g} km"
                       + (f", cluster of {int(k.cluster_size)}" if k.get("cluster_id", -1) >= 0 else ""))
        cls = k.E_class_label
        pol = {"pm25": "PM2.5", "pm10": "PM10", "so2": "SO2", "nox": "NOx"}.get(ef["pollutant"], ef["pollutant"])
        why.append(f"expected {pol} {k.E_expected:.2f} t/yr ({cls} {k[f'p_{cls}']:.0%})")
        if str(k.get("abstain", "")).lower() == "true":
            why.append("model abstained: technology uncertain - verify in the field")
        elif k.uncertainty_level == "high":
            why.append(f"technology uncertain (max probability {k[f'p_{cls}']:.0%})")
        if str(k.get("ood", "")).lower() == "true":
            why.append("image unlike training data (out-of-distribution)")
        if k.get("type_agreement") == "disagree":
            why.append(f"APAD inventory says {k.apad_type}: possible technology change or label error")
        if bool(k.get("in_hotspot_fdr05", False)):
            why.append("inside a statistically significant hotspot (FDR 5%)")
        if pd.notna(k.get("cpcb_nearest_km")) and k.cpcb_nearest_km <= cfg["cpcb_context_km"]:
            why.append(f"context: CPCB station {k.cpcb_nearest_km:.0f} km away reports PM2.5 "
                       f"{k.cpcb_nearest_pm25:.0f} ug/m3 (not attributable to this kiln)")
        out.append("; ".join(why))
    return out


def to_geojson(df: pd.DataFrame, cols: list[str]) -> dict:
    feats = []
    for r in df[["lat", "lon", *cols]].to_dict("records"):
        props = {}
        for c in cols:
            v = r[c]
            if isinstance(v, (float, np.floating)):
                v = None if np.isnan(v) else round(float(v), 5)
            elif isinstance(v, (np.integer,)):
                v = int(v)
            elif isinstance(v, (np.bool_,)):
                v = bool(v)
            props[c] = v
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(r["lon"], 6),
                                                                                      round(r["lat"], 6)]},
                      "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config" / "risk.yaml"))
    ap.add_argument("--sims", type=int, default=None, help="override mc.n_sims")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    if args.sims:
        cfg["mc"]["n_sims"] = args.sims
    df = pd.read_csv(PROCESSED / "risk_inputs.csv", low_memory=False)
    ef = json.loads((INTERIM / "emission_factors.json").read_text())
    log.info("Monte Carlo: %d kilns x %d simulations", len(df), cfg["mc"]["n_sims"])

    res, stab = simulate(df, ef, cfg)
    df = pd.concat([df, res], axis=1)
    df = pd.concat([df, policy(df, cfg)], axis=1)
    df["reasons"] = reasons(df, cfg, ef)
    df = df.sort_values("priority_rank").reset_index(drop=True)
    df.to_csv(PROCESSED / "kiln_intelligence.csv", index=False)

    rank_cols = ["priority_rank", "kiln_id", "lat", "lon", "state", "priority_category", "risk_level",
                 "uncertainty_level", "priority_score", "P_top", "R_mean", "R_sd", "E_expected", "E_class_label",
                 *[f"p_{c}" for c in CLASSES], "P_exposure", "D_density", "cluster_id", "match_status", "reasons"]
    df[[c for c in rank_cols if c in df.columns]].to_csv(PROCESSED / "inspection_ranking.csv", index=False)
    geo_cols = [c for c in ["kiln_id", "state", "source", "match_status", "label", "pred", "E_class_label",
                            *[f"p_{c}" for c in CLASSES], "maxprob", "abstain", "ood", "uncertainty_level",
                            "E_expected", "pop_1km", "pop_2km", "pop_5km", "D_density", "cluster_id",
                            "cpcb_nearest_station", "cpcb_nearest_km", "cpcb_nearest_pm25", "R_mean", "R_sd",
                            "R_p05", "R_p95", "P_top", "risk_level", "priority_category", "priority_score",
                            "priority_rank", "reasons"] if c in df.columns]
    (PROCESSED / "kiln_intelligence.geojson").write_text(json.dumps(to_geojson(df, geo_cols)), encoding="utf-8")

    cl_path = PROCESSED / "clusters.csv"
    if cl_path.exists():
        cl = pd.read_csv(cl_path)
        if len(cl):
            agg = df[df.cluster_id >= 0].groupby("cluster_id").agg(
                R_mean=("R_mean", "mean"), high_or_critical=("priority_category", lambda s: int(s.isin(ORDER[:2]).sum())),
                verification_needed=("uncertainty_level", lambda s: int((s == "high").sum())))
            cl.drop(columns=[c for c in agg.columns if c in cl.columns]).merge(
                agg, left_on="cluster_id", right_index=True, how="left").to_csv(cl_path, index=False)

    summ = {"stability": stab, "categories": df.priority_category.value_counts().reindex(ORDER, fill_value=0).to_dict(),
            "emission_factors": ef, "config": cfg}
    (REPORTS / "monte_carlo.json").write_text(json.dumps(summ, indent=2, default=float), encoding="utf-8")
    top = df.head(15)[["priority_rank", "kiln_id", "state", "priority_category", "P_top", "E_expected",
                       "P_exposure", "D_density"]].round(3)
    L = ["# Inspection priority summary\n",
         f"{len(df):,} kilns, {stab['n_sims']} simulations. Ranking stability: mean Spearman vs deterministic "
         f"{stab['mean_spearman_vs_base']:.3f} (5th pct {stab['p05_spearman']:.3f}); top-{stab['top_n']} overlap "
         f"{stab['mean_top_set_overlap']:.1%}; {stab['kilns_always_top']} kilns in the top set in every simulation.\n",
         "## Categories\n", pd.Series(summ["categories"]).to_string(), "\n", "## Top 15\n", top.to_string(index=False),
         "\nThe system identifies potential environmental concern and recommends inspection order. It does not "
         "establish that any kiln violates regulations or caused a measured pollution level.\n"]
    (REPORTS / "priority_summary.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
