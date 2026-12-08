"""CPCB station table for the web app (used by 15_export_frontend.py and live_server.py)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

POLS = ("PM2.5", "PM10", "NO2", "SO2", "CO", "OZONE", "NH3")


def build_stations(long_csv: Path) -> tuple[list[dict], str | None]:
    """Latest reading of every pollutant per station, plus the newest reading time overall."""
    if not Path(long_csv).exists():
        return [], None
    c = pd.read_csv(long_csv)
    if c.empty:
        return [], None
    c["t"] = pd.to_datetime(c.last_update, dayfirst=True, errors="coerce")
    c["avg_value"] = pd.to_numeric(c.avg_value, errors="coerce")
    latest = c.sort_values("t").groupby(["station", "pollutant_id"]).tail(1)
    piv = latest.pivot_table(index=["station", "city", "state", "latitude", "longitude"], columns="pollutant_id",
                             values="avg_value", aggfunc="first").reset_index()
    tmax = latest.groupby("station").t.max()
    out = []
    for r in piv.to_dict("records"):
        out.append({"station": r["station"], "city": r["city"], "state": r["state"],
                    "lat": float(r["latitude"]), "lon": float(r["longitude"]),
                    "readings": {p: (None if pd.isna(r.get(p)) else float(r[p])) for p in POLS if p in r},
                    "updated": None if pd.isna(tmax.get(r["station"])) else tmax[r["station"]].isoformat()})
    t = None if c.t.isna().all() else c.t.max().isoformat()
    return out, t


def station_history(long_csv: Path, station: str, pollutants=("PM2.5", "PM10")) -> list[dict]:
    if not Path(long_csv).exists():
        return []
    c = pd.read_csv(long_csv)
    c = c[(c.station == station) & c.pollutant_id.isin(pollutants)].copy()
    c["t"] = pd.to_datetime(c.last_update, dayfirst=True, errors="coerce")
    c["avg_value"] = pd.to_numeric(c.avg_value, errors="coerce")
    c = c.dropna(subset=["t"]).sort_values("t").drop_duplicates(["t", "pollutant_id"])
    w = c.pivot_table(index="t", columns="pollutant_id", values="avg_value", aggfunc="first").reset_index()
    return [{"t": r["t"].isoformat(), **{p: (None if pd.isna(r.get(p)) else float(r[p])) for p in pollutants if p in r}}
            for r in w.to_dict("records")]
