"""Dataset 3 - CPCB ambient air quality.

Route A (default) - data.gov.in OGD API, resource 3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69
  "Real time Air Quality Index from various locations" (CPCB CAAQMS, hourly).
  Free key: sign in at https://data.gov.in -> My Account -> API key, put it in .env as DATA_GOV_IN_API_KEY.
  This is a SNAPSHOT of the latest hour only. Run it on a schedule (cron / Task Scheduler) to build
  your own history; each run is saved as a timestamped file and appended to a long table.

Route B (--openaq) - OpenAQ v3 API, for HISTORICAL daily values from Indian stations (mostly CPCB).
  Free key at https://explore.openaq.org -> put it in .env as OPENAQ_API_KEY.

  python scripts/04_download_cpcb.py                       # snapshot of all stations
  python scripts/04_download_cpcb.py --openaq --from 2024-10-01 --to 2025-06-30 --bbox 73,23,89,32

Outputs:
  data/raw/cpcb/snapshots/aqi_<UTC timestamp>.csv
  data/interim/cpcb_long.csv          (all snapshots, de-duplicated)
  data/interim/cpcb_stations.csv      (station, lat, lon, state, city)
  data/raw/openaq/locations_IN.json, data/interim/openaq_daily.csv   (route B)

Reminder: these are AMBIENT concentrations, never kiln emissions. Keep them as a separate map layer.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, RAW, get_json, get_logger  # noqa: E402

log = get_logger("04_cpcb")
OGD_URL = "https://api.data.gov.in/resource/3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
OPENAQ = "https://api.openaq.org/v3"


# ---------------------------------------------------------------- Route A: data.gov.in
def fetch_ogd_snapshot(api_key: str, page: int = 1000) -> pd.DataFrame:
    records, offset = [], 0
    while True:
        js = get_json(OGD_URL, params={"api-key": api_key, "format": "json", "limit": page, "offset": offset})
        batch = js.get("records", [])
        records.extend(batch)
        total = int(js.get("total", 0) or 0)
        log.info("  fetched %d / %s records", len(records), total or "?")
        if not batch or (total and len(records) >= total):
            break
        offset += page
    df = pd.DataFrame.from_records(records)
    if df.empty:
        sys.exit("data.gov.in returned no records - check the API key or whether the resource is up.")
    for c in ("latitude", "longitude", "min_value", "max_value", "avg_value"):
        if c in df:
            df[c] = pd.to_numeric(df[c].replace({"NA": None}), errors="coerce")
    df["fetched_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return df


def run_ogd() -> None:
    key = os.environ.get("DATA_GOV_IN_API_KEY")
    if not key:
        sys.exit("Set DATA_GOV_IN_API_KEY in .env (free key from data.gov.in -> My Account).")
    df = fetch_ogd_snapshot(key)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    snap = RAW / "cpcb" / "snapshots" / f"aqi_{stamp}.csv"
    snap.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(snap, index=False)

    long_path = INTERIM / "cpcb_long.csv"
    if long_path.exists():
        df = pd.concat([pd.read_csv(long_path), df], ignore_index=True)
    keys = [c for c in ("station", "pollutant_id", "last_update") if c in df]
    df = df.drop_duplicates(subset=keys, keep="last")
    df.to_csv(long_path, index=False)

    st_cols = [c for c in ("station", "state", "city", "latitude", "longitude") if c in df]
    stations = df[st_cols].drop_duplicates("station")
    stations.to_csv(INTERIM / "cpcb_stations.csv", index=False)
    log.info("snapshot -> %s | long table %d rows | %d stations", snap.name, len(df), len(stations))


# ---------------------------------------------------------------- Route B: OpenAQ v3
def openaq_paged(path: str, key: str, params: dict, max_pages: int = 50) -> list[dict]:
    out = []
    for page in range(1, max_pages + 1):
        js = get_json(f"{OPENAQ}{path}", params={**params, "limit": 1000, "page": page},
                      headers={"X-API-Key": key})
        res = js.get("results", [])
        out.extend(res)
        if len(res) < 1000:
            break
    return out


def run_openaq(date_from: str, date_to: str, bbox: str | None, params: set[str], max_sensors: int) -> None:
    key = os.environ.get("OPENAQ_API_KEY")
    if not key:
        sys.exit("Set OPENAQ_API_KEY in .env (free from explore.openaq.org).")
    q = {"iso": "IN"}
    if bbox:
        q = {"bbox": bbox}  # minLon,minLat,maxLon,maxLat
    locs = openaq_paged("/locations", key, q)
    (RAW / "openaq").mkdir(parents=True, exist_ok=True)
    (RAW / "openaq" / "locations_IN.json").write_text(json.dumps(locs))
    log.info("OpenAQ: %d locations", len(locs))

    sensors = []
    for loc in locs:
        coords = loc.get("coordinates") or {}
        for s in loc.get("sensors", []):
            pname = (s.get("parameter") or {}).get("name", "").lower()
            if pname in params:
                sensors.append({"sensor_id": s["id"], "parameter": pname,
                                "units": (s.get("parameter") or {}).get("units"),
                                "location_id": loc["id"], "location": loc.get("name"),
                                "provider": (loc.get("provider") or {}).get("name"),
                                "lat": coords.get("latitude"), "lon": coords.get("longitude")})
    log.info("OpenAQ: %d sensors for %s (capped at %d)", len(sensors), sorted(params), max_sensors)

    rows = []
    for i, s in enumerate(sensors[:max_sensors], 1):
        days = openaq_paged(f"/sensors/{s['sensor_id']}/days", key,
                            {"datetime_from": date_from, "datetime_to": date_to}, max_pages=5)
        for d in days:
            period = (d.get("period") or {}).get("datetimeFrom") or {}
            summ = d.get("summary") or {}
            rows.append({**s, "date": period.get("utc", "")[:10], "value": d.get("value"),
                         "min": summ.get("min"), "max": summ.get("max"),
                         "coverage_pct": (d.get("coverage") or {}).get("percentComplete")})
        if i % 25 == 0:
            log.info("  %d/%d sensors", i, min(len(sensors), max_sensors))
    out = pd.DataFrame(rows)
    out.to_csv(INTERIM / "openaq_daily.csv", index=False)
    log.info("OpenAQ daily -> %s (%d rows)", INTERIM / "openaq_daily.csv", len(out))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--openaq", action="store_true", help="historical route via OpenAQ v3")
    ap.add_argument("--from", dest="date_from", default="2024-10-01")
    ap.add_argument("--to", dest="date_to", default="2025-06-30")
    ap.add_argument("--bbox", default=None, help="minLon,minLat,maxLon,maxLat (e.g. IGP: 73,23,89,32)")
    ap.add_argument("--params", default="pm25,pm10,so2,no2")
    ap.add_argument("--max-sensors", type=int, default=400)
    args = ap.parse_args()
    if args.openaq:
        run_openaq(args.date_from, args.date_to, args.bbox,
                   {p.strip().lower() for p in args.params.split(",")}, args.max_sensors)
    else:
        run_ogd()


if __name__ == "__main__":
    main()
