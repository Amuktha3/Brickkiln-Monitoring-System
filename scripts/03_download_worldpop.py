"""Dataset 4 - WorldPop gridded population for India (WorldPop REST API, no key needed).

The REST API (https://hub.worldpop.org/rest/data) is queried to discover the dataset rather than
hard-coding a URL, because WorldPop now publishes both Global1 (2000-2020) and Global2 (2015-2030).
Default: newest project whose name mentions 2015-2030 / Global2, ISO3=IND, year 2025.
Falls back to wpgp (Global1, 2020) if Global2 is not exposed by the API.

  python scripts/03_download_worldpop.py --list            # show projects & years, download nothing
  python scripts/03_download_worldpop.py                   # India 2025 GeoTIFF (~100 m)
  python scripts/03_download_worldpop.py --alias wpgp --year 2020

Rate limit: 1000 API calls/day without a key. Licence: CC BY 4.0.
Output: data/raw/worldpop/<file>.tif + worldpop_meta.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import RAW, download, get_json, get_logger  # noqa: E402

log = get_logger("03_worldpop")
API = "https://hub.worldpop.org/rest/data"
OUT = RAW / "worldpop"


def list_projects() -> list[dict]:
    return get_json(f"{API}/pop")["data"]


def pick_alias(projects: list[dict]) -> str:
    def score(p):
        txt = f"{p.get('alias', '')} {p.get('name', '')} {p.get('title', '')}".lower()
        s = 0
        s += 10 if ("2015-2030" in txt or "global2" in txt or "g2" in p.get("alias", "").lower()) else 0
        s += 3 if "constrained" in txt and "unconstrained" not in txt else 0
        s += 2 if "100m" in txt or "100 m" in txt else 0
        s -= 5 if ("age" in txt or "sex" in txt) else 0
        return s

    best = max(projects, key=score)
    if score(best) < 10:
        log.warning("No Global2 project found via API, falling back to 'wpgp' (Global1, up to 2020)")
        return "wpgp"
    return best["alias"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iso3", default="IND")
    ap.add_argument("--year", type=int, default=2025)
    ap.add_argument("--alias", default=None, help="WorldPop project alias (see --list)")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    projects = list_projects()
    if args.list:
        for p in projects:
            print(f"{p.get('alias'):<22} {p.get('name')}")
    alias = args.alias or pick_alias(projects)
    entries = get_json(f"{API}/pop/{alias}", params={"iso3": args.iso3})["data"]
    years = sorted({int(e["popyear"]) for e in entries if str(e.get("popyear", "")).isdigit()})
    log.info("alias=%s iso3=%s available years: %s", alias, args.iso3, years)
    if args.list:
        for e in entries:
            print(e.get("popyear"), e.get("title"), *e.get("files", []), sep="  |  ")
        return

    if not years:
        sys.exit(f"No yearly entries for {alias}/{args.iso3}")
    if args.year in years:
        year = args.year
    else:  # closest available year, preferring earlier ones
        year = min(years, key=lambda y: (abs(y - args.year), y > args.year))
    if year != args.year:
        log.warning("year %s not available for %s; using %s", args.year, alias, year)
    entry = next(e for e in entries if str(e.get("popyear")) == str(year))
    tifs = [u for u in entry.get("files", []) if u.lower().endswith((".tif", ".tiff"))]
    if not tifs:
        sys.exit(f"No GeoTIFF in entry: {json.dumps(entry, indent=2)[:1500]}")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "worldpop_meta.json").write_text(json.dumps({"alias": alias, **entry}, indent=2))
    for url in tifs:
        log.info("downloading %s (India rasters are several hundred MB)", url)
        download(url, OUT / Path(url).name)
    log.info("Citation/licence: %s", entry.get("citation") or entry.get("license") or "see worldpop_meta.json")


if __name__ == "__main__":
    main()
