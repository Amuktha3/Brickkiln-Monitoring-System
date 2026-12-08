"""Dataset 2 - APAD IGP brick-kiln inventory + emissions.

Two API routes, both anonymous:
  1. AWS Open Data (S3, ap-southeast-1 - the registry page wrongly says ap-south-1; no account): s3://assetdata-igp/asset_igp_csvs/Brick_Kilns_IND_coal.csv
     fetched over plain HTTPS, so boto3 is not required.
  2. GitHub REST API: lists the APAD-Asset-Data repo tree and downloads every Brick Kiln file
     (corrected/ and with_FPs/ versions, CSV + GeoJSON + XLSX, coal + biomass emissions),
     keeping the repo folder structure so the cleaned vs false-positive versions stay separate.

Outputs: data/raw/apad/s3/...   data/raw/apad/github/<repo path>   data/raw/apad/MANIFEST.csv

Licence: CC BY 4.0 (per AWS registry). Cite the APAD Scientific Data (2025) paper,
doi:10.1038/s41597-025-05148-9, and check the licence of each file you use.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import RAW, download, get_json, get_logger  # noqa: E402

log = get_logger("02_apad")
OUT = RAW / "apad"
S3_BUCKET = "assetdata-igp"
S3_REGION = "ap-southeast-1"  # AWS registry says ap-south-1, but S3 redirects to ap-southeast-1
S3_KEYS = ["asset_igp_csvs/Brick_Kilns_IND_coal.csv"]
GH_REPO = "APAD2024/APAD-Asset-Data"
WANTED_EXT = {".csv", ".geojson", ".xlsx", ".json", ".md"}


def s3_list(prefix: str) -> list[str]:
    """Anonymous ListObjectsV2 over HTTPS (works for public buckets)."""
    import xml.etree.ElementTree as ET

    import requests

    url = f"https://{S3_BUCKET}.s3.{S3_REGION}.amazonaws.com/"
    r = requests.get(url, params={"list-type": "2", "prefix": prefix}, timeout=60)
    if r.status_code != 200:
        log.warning("S3 listing not permitted (%s); falling back to known keys", r.status_code)
        return []
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    return [k.text for k in ET.fromstring(r.content).findall(".//s3:Contents/s3:Key", ns)]


def fetch_s3(manifest: list) -> None:
    keys = s3_list("asset_igp_csvs/") or S3_KEYS
    keys = [k for k in keys if "brick" in k.lower() and "ind" in k.lower()] or S3_KEYS
    for key in keys:
        url = f"https://{S3_BUCKET}.s3.{S3_REGION}.amazonaws.com/{quote(key)}"
        try:
            dest = download(url, OUT / "s3" / key)
        except Exception as e:
            log.warning("S3 download failed for %s (%s); the GitHub copy will be used instead", key, e)
            continue
        with open(dest, "rb") as f:
            head = f.read(2000)
        looks_xml = head.lstrip().startswith(b"<")
        if looks_xml and b"<Endpoint>" in head:
            endpoint = head.split(b"<Endpoint>")[1].split(b"</Endpoint>")[0].decode()
            log.warning("S3 redirected to %s; retrying there", endpoint)
            dest.unlink()
            dest = download(f"https://{endpoint}/{quote(key)}", OUT / "s3" / key)
            with open(dest, "rb") as f:
                looks_xml = f.read(200).lstrip().startswith(b"<")
        if looks_xml or dest.stat().st_size < 1000:
            log.warning("S3 returned an error page or empty file for %s; deleting it. "
                        "Use the GitHub corrected/ file instead.", key)
            dest.unlink()
            continue
        manifest.append(["s3", key, url, dest.stat().st_size])


def fetch_github(manifest: list, branch: str, countries: set[str]) -> None:
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    tree = get_json(f"https://api.github.com/repos/{GH_REPO}/git/trees/{branch}",
                    params={"recursive": "1"}, headers=headers)
    if tree.get("truncated"):
        log.warning("GitHub tree listing truncated; some files may be missed")
    blobs = [t for t in tree["tree"] if t["type"] == "blob"]
    kiln = [t for t in blobs if "brick" in t["path"].lower() and Path(t["path"]).suffix.lower() in WANTED_EXT]
    if countries:
        kiln = [t for t in kiln if Path(t["path"]).suffix == ".md"
                or any(c in t["path"].upper() for c in countries)]
    log.info("GitHub: %d brick-kiln files matched", len(kiln))
    for t in kiln:
        path = t["path"]
        if t.get("size", 0) > 100e6:
            log.warning("skipping very large file (%.0f MB): %s", t["size"] / 1e6, path)
            continue
        url = f"https://raw.githubusercontent.com/{GH_REPO}/{branch}/{quote(path)}"
        try:
            dest = download(url, OUT / "github" / path)
        except Exception as e:  # LFS pointers or renamed files
            log.warning("failed %s: %s", path, e)
            continue
        if dest.stat().st_size < 300 and dest.read_text(errors="ignore").startswith("version https://git-lfs"):
            log.warning("%s is a Git LFS pointer; download it via the GitHub web UI", path)
        manifest.append(["github", path, url, dest.stat().st_size])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--countries", default="IND,INDIA",
                    help="comma list of tokens a path must contain (empty = all countries)")
    ap.add_argument("--no-s3", action="store_true")
    ap.add_argument("--no-github", action="store_true")
    args = ap.parse_args()

    manifest: list = []
    if not args.no_s3:
        fetch_s3(manifest)
    if not args.no_github:
        countries = {c.strip().upper() for c in args.countries.split(",") if c.strip()}
        fetch_github(manifest, args.branch, countries)

    with open(OUT / "MANIFEST.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "path", "url", "bytes"])
        w.writerows(manifest)
    log.info("APAD: %d files, manifest at %s", len(manifest), OUT / "MANIFEST.csv")


if __name__ == "__main__":
    main()
