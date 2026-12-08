"""Shared helpers: project paths, logging, resumable HTTP downloads."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW = DATA / "raw"
INTERIM = DATA / "interim"
PROCESSED = DATA / "processed"
REPORTS = DATA / "reports"

for _p in (RAW, INTERIM, PROCESSED, REPORTS):
    _p.mkdir(parents=True, exist_ok=True)

try:  # optional .env support for API keys
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    return logging.getLogger(name)


log = get_logger("geomkin.common")

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "GeoM-KIN research pipeline (academic)"


def get_json(url: str, params: dict | None = None, headers: dict | None = None,
             retries: int = 4, timeout: int = 60) -> dict:
    """GET a JSON endpoint with exponential back-off on 429/5xx."""
    for attempt in range(retries):
        r = SESSION.get(url, params=params, headers=headers, timeout=timeout)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            wait = 2 ** attempt * 2
            log.warning("HTTP %s from %s, retrying in %ss", r.status_code, url, wait)
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Failed after {retries} attempts: {url}")


def download(url: str, dest: Path, chunk: int = 1 << 20, overwrite: bool = False,
             retries: int = 20) -> Path:
    """Stream a file to disk; on a dropped connection, wait and resume from the .part file."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not overwrite:
        log.info("exists, skipping: %s", dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest)
        return dest
    for attempt in range(1, retries + 1):
        try:
            return _download_once(url, dest, chunk)
        except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError,
                requests.exceptions.Timeout) as e:
            if attempt == retries:
                raise
            wait = min(60, 5 * attempt)
            log.warning("connection dropped (%s); resuming in %ss (attempt %d/%d)",
                        type(e).__name__, wait, attempt, retries)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def _download_once(url: str, dest: Path, chunk: int) -> Path:
    part = dest.with_suffix(dest.suffix + ".part")
    done = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={done}-"} if done else {}
    with SESSION.get(url, stream=True, headers=headers, timeout=120) as r:
        if r.status_code == 416:  # already complete
            part.rename(dest)
            return dest
        r.raise_for_status()
        mode = "ab" if r.status_code == 206 else "wb"
        total = int(r.headers.get("Content-Length", 0)) + (done if mode == "ab" else 0)
        written = done if mode == "ab" else 0
        last = time.time()
        with open(part, mode) as f:
            for block in r.iter_content(chunk):
                f.write(block)
                written += len(block)
                if time.time() - last > 30:
                    pct = f"{100 * written / total:.1f}%" if total else f"{written / 1e6:.0f} MB"
                    log.info("  %s ... %s", dest.name, pct)
                    last = time.time()
    part.rename(dest)
    log.info("saved %s (%.1f MB)", dest.name, dest.stat().st_size / 1e6)
    return dest
