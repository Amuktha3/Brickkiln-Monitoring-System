"""Sanity checks for the emission and population numbers shown in the app.

  python scripts/17_check_emissions_population.py      -> data/reports/emissions_population_check.md

Emissions
  * per APAD file (coal / biomass) and technology: the distinct emission factors, capacities and t/yr values,
    the implied PM2.5 per tonne of brick, and whether t/yr = EF x capacity holds (to find a unit mix-up)
  * for matched kilns: does our expected emission equal APAD's own record? Every mismatch is classified
    (technology disagreement, CFCBK assumption, fuel scenario, other)
Population
  * per-kiln WorldPop sums within 1 / 2 / 5 km: zeros, monotonicity, implied density
  * agreement with APAD's own pop1km for the same kilns (independent calculation)
  * the 10 most exposed kilns with coordinates, to spot-check on a map
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, RAW, REPORTS, get_logger  # noqa: E402

log = get_logger("17_check")
L: list[str] = []


def p(t=""):
    L.append(t)


def tbl(df):
    try:
        p(df.to_markdown(index=False))
    except ImportError:
        p("```\n" + df.to_string(index=False) + "\n```")


def find(parts):
    for f in sorted((RAW / "apad").rglob("*.csv")):
        s = str(f).lower().replace("\\", "/")
        if all(x in s for x in parts):
            return f
    return None


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p("# Emission and population check\n")

    # ------------------------------------------------------------ APAD files
    p("## 1. APAD emission records\n")
    for fuel in ("coal", "biomass"):
        f = find(["/corrected/", f"ind_{fuel}"])
        if f is None:
            p(f"_no corrected {fuel} file_")
            continue
        a = pd.read_csv(f, low_memory=False)
        a.columns = [c.strip().lower() for c in a.columns]
        cap = "capacity_tonnes" if "capacity_tonnes" in a else None
        raw = {}
        for c in ("emfpm25", "pm25_t_yr", cap):
            if c and c in a and not pd.api.types.is_numeric_dtype(a[c]):   # stored as text, e.g. "51.03" or "1,200"
                raw[c] = a[c].dropna().astype(str).unique()[:3]
                a[c] = pd.to_numeric(a[c].astype(str).str.replace(",", "").str.strip(), errors="coerce")
        if raw:
            p(f"_{fuel}: text columns converted to numbers; raw examples: " +
              "; ".join(f"{c} = {', '.join(map(repr, v))}" for c, v in raw.items()) + "_\n")
        rows = []
        for t, g in a.groupby("type"):
            r = {"file": fuel, "type": t, "kilns": len(g)}
            for c in ("emfpm25", "pm25_t_yr", cap):
                if c and c in g:
                    u = g[c].dropna().unique()
                    r[c] = ", ".join(f"{v:g}" if isinstance(v, (int, float)) else str(v) for v in u[:3]) + (" …" if len(u) > 3 else "")
            if cap and "pm25_t_yr" in g and "emfpm25" in g:
                pm, ef, cp = g.pm25_t_yr.median(), g.emfpm25.median(), g[cap].median()
                r["kg PM2.5 per t brick"] = round(1000 * pm / cp, 3) if cp else None
                r["t_yr / (EF x capacity)"] = f"{pm / (ef * cp):.3g}" if ef and cp else None
            rows.append(r)
        tbl(pd.DataFrame(rows))
        p()
    p("If `t_yr / (EF x capacity)` is 0.001 the EF is in kg/t; 1e-06 means g/t. If coal and biomass differ by a large "
      "factor in `kg PM2.5 per t brick`, the two files use different units or methods. Check the APAD paper "
      "(doi:10.1038/s41597-025-05148-9) before quoting tonnes. **The ranking does not depend on this** (it uses ranks), "
      "only the tonnes shown do. Choose the scenario with `fuel_scenario` in config/risk.yaml.\n")

    # ------------------------------------------------------------ our numbers vs APAD
    ki = PROCESSED / "kiln_intelligence.csv"
    if not ki.exists():
        sys.exit("kiln_intelligence.csv missing - run 13 and 14 first")
    k = pd.read_csv(ki, low_memory=False)
    ef = json.loads((INTERIM / "emission_factors.json").read_text())
    fuel = ef["fuel_scenario"]
    p(f"## 2. Our expected emissions vs APAD's own record (scenario: {fuel})\n")
    p(f"Emission factors used: {ef['ef']} t/yr. Notes: {ef['notes']}\n")
    col = {"coal": "pm25_t_yr_coal", "biomass": "pm25_t_yr_biomass"}.get(fuel)
    m = k[(k.source == "SKDB+APAD") & k.get(col, pd.Series(np.nan, index=k.index)).notna()].copy() if col else pd.DataFrame()
    if len(m):
        same = np.isclose(m.E_expected, m[col], rtol=1e-3)
        reason = np.where(same, "equal",
                          np.where(m.E_class_label.eq("CFCBK"), "CFCBK (APAD records it as FCBK)",
                                   np.where(m.type_agreement.eq("disagree"), "technology disagrees (SKDB vs APAD)",
                                            "other - investigate")))
        tbl(pd.Series(reason).value_counts().rename_axis("matched kilns").reset_index(name="count"))
        p("\nOur value = technology x emission factor; APAD's value uses APAD's own technology label. "
          "They differ only where the two sources disagree on the technology. That is expected and shown "
          "in the app. Any `other` rows indicate a bug.\n")
    p("Every kiln of the same technology gets the same emission, because APAD has no kiln-specific data "
      "(capacity is one national average). Kiln-to-kiln differences in the app come from technology "
      "probabilities only.\n")

    # ------------------------------------------------------------ population
    p("## 3. Population within 1 / 2 / 5 km (WorldPop 2024, 100 m, constrained)\n")
    pc = [c for c in ("pop_1km", "pop_2km", "pop_5km") if c in k]
    d = k[pc].describe(percentiles=[.1, .25, .5, .75, .9]).T.round(0)
    tbl(d.reset_index().rename(columns={"index": "radius"}))
    zeros = {c: f"{(k[c] == 0).mean():.1%}" for c in pc}
    bad = int(((k.pop_1km > k.pop_2km + 1) | (k.pop_2km > k.pop_5km + 1)).sum())
    dens = (k.pop_2km / (np.pi * 4)).median()
    p(f"\nShare of kilns with zero people: {zeros}. Non-monotonic rows (should be 0): **{bad}**. "
      f"Median implied density within 2 km: **{dens:,.0f} people/km²**.\n")
    p("WorldPop *constrained* places people only on mapped settlement pixels, so a kiln standing in open fields "
      "can have zero people within 1 km even though a village sits 1.5 km away. That is a property of the "
      "dataset, not an error. The 2 km and 5 km radii are more robust.\n")
    if "apad_pop1km" in k:
        mm = k[k.apad_pop1km.notna() & k.pop_1km.notna()]
        if len(mm) > 30:
            rho = mm.pop_1km.rank().corr(mm.apad_pop1km.rank())
            ratio = (mm.pop_1km / mm.apad_pop1km.replace(0, np.nan)).median()
            p(f"### Agreement with APAD's own `pop1km` ({len(mm):,} matched kilns)\n")
            p(f"Spearman rank correlation **{rho:.2f}**; median ratio ours / APAD **{ratio:.2f}**.\n")
            p("Rank correlation well above 0.5 means both calculations agree on which kilns are more exposed. "
              "A ratio far from 1 is expected if APAD used a different population source, year or method "
              "(its README does not document `pop1km`). A rank correlation near 0 would indicate a bug.\n")
    top = k.nlargest(10, "pop_2km")[["kiln_id", "state", "lat", "lon", "pop_1km", "pop_2km", "pop_5km"]].round(5)
    p("### Most exposed kilns (check a few on Google Maps)\n")
    tbl(top)
    (REPORTS / "emissions_population_check.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
