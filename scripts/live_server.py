"""GeoM-KIN live server: serves the web app and keeps the CPCB layer genuinely live.

    python scripts\\live_server.py                  # http://localhost:8000, fetch CPCB every 15 min
    python scripts\\live_server.py --every 30 --port 8080

What "live" means here: data.gov.in publishes the latest hourly CPCB reading of every station. The server
fetches it on start, then every --every minutes (and when you press "Refresh live data"), appends it to
data/interim/cpcb_long.csv, rebuilds frontend_data/stations.json and updates meta.json. The app polls the
server and redraws stations, kiln ambient context and station history as soon as new data arrives.
Kiln locations, emissions and priorities are model outputs - they change only when you re-run the pipeline.

API: GET /api/status   GET|POST /api/refresh   GET /api/history?station=<name>
Needs DATA_GOV_IN_API_KEY in .env.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geomkin.cpcb import build_stations, station_history  # noqa: E402

APP = ROOT / "frontend" / "app"
DATA = ROOT / "frontend_data"
LONG = ROOT / "data" / "interim" / "cpcb_long.csv"
STATE = {"lastFetch": None, "lastReading": None, "nextFetch": None, "error": None, "fetching": False,
         "stations": 0, "fetches": 0, "hasKey": None, "everyMin": 15}
LOCK = threading.Lock()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def has_key() -> bool:
    try:
        from dotenv import dotenv_values

        v = dotenv_values(ROOT / ".env").get("DATA_GOV_IN_API_KEY") or os.environ.get("DATA_GOV_IN_API_KEY")
    except ImportError:
        v = os.environ.get("DATA_GOV_IN_API_KEY")
    return bool(v) and "PASTE" not in v.upper()


def rebuild_station_files():
    st, t = build_stations(LONG)
    (DATA / "stations.json").write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")
    mp = DATA / "meta.json"
    if mp.exists():
        meta = json.loads(mp.read_text(encoding="utf-8"))
        meta.setdefault("dataTimestamps", {})["cpcbLatestReading"] = t
        meta.setdefault("counts", {})["stations"] = len(st)
        meta["liveFetchedAt"] = STATE["lastFetch"]
        mp.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    STATE["stations"], STATE["lastReading"] = len(st), t


def fetch():
    with LOCK:
        if STATE["fetching"]:
            return
        STATE["fetching"] = True
    try:
        STATE["hasKey"] = has_key()
        if not STATE["hasKey"]:
            STATE["error"] = "DATA_GOV_IN_API_KEY missing in .env - showing the last saved snapshot"
        else:
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "04_download_cpcb.py")], cwd=ROOT,
                               capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                STATE["error"] = (r.stderr or r.stdout).strip().splitlines()[-1][:300] if (r.stderr or r.stdout) else "fetch failed"
            else:
                STATE["error"] = None
                STATE["fetches"] += 1
            STATE["lastFetch"] = now()
        rebuild_station_files()
    except Exception as e:  # keep serving whatever we have
        STATE["error"] = f"{type(e).__name__}: {e}"
    finally:
        STATE["fetching"] = False


def scheduler(every_min: int):
    while True:
        STATE["nextFetch"] = datetime.fromtimestamp(time.time() + every_min * 60, timezone.utc).isoformat(timespec="seconds")
        time.sleep(every_min * 60)
        fetch()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(APP), **k)

    def log_message(self, fmt, *args):  # quieter console
        if "/api/" in (args[0] if args else ""):
            return
        super().log_message(fmt, *args)

    def send_json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def translate_path(self, path):
        u = unquote(urlparse(path).path)
        if u.startswith("/data/"):
            f = (DATA / u[len("/data/"):]).resolve()
            if DATA.resolve() in f.parents:
                return str(f)
        return super().translate_path(path)

    def end_headers(self):
        if urlparse(self.path).path.startswith("/data/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/status":
            return self.send_json({"live": True, **STATE, "serverTime": now()})
        if u.path == "/api/refresh":
            fetch()
            return self.send_json({"live": True, **STATE, "serverTime": now()})
        if u.path == "/api/history":
            s = parse_qs(u.query).get("station", [""])[0]
            return self.send_json(station_history(LONG, s))
        return super().do_GET()

    do_POST = do_GET


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--every", type=int, default=15, help="minutes between CPCB fetches")
    ap.add_argument("--no-fetch", action="store_true", help="serve only, never call the API")
    a = ap.parse_args()
    if not (DATA / "kilns.json").exists():
        sys.exit("frontend_data/kilns.json missing - run python scripts\\15_export_frontend.py first")
    STATE["everyMin"] = a.every
    STATE["hasKey"] = has_key()
    if not a.no_fetch:
        print("fetching the latest CPCB snapshot ...")
        fetch()
        print("  " + (f"ok: {STATE['stations']} stations, latest reading {STATE['lastReading']}"
                      if not STATE["error"] else STATE["error"]))
        threading.Thread(target=scheduler, args=(a.every,), daemon=True).start()
    else:
        rebuild_station_files()
    url = f"http://localhost:{a.port}/index.html#map"
    print(f"GeoM-KIN running at {url}  (Ctrl+C to stop)")
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
