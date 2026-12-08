"""Create a small synthetic project tree that mimics the real data layout, for pipeline tests.

  python tests/make_synthetic.py <project_root>

Writes: data/interim/skdb_tiles.csv, skdb_kilns.csv (calibrated geometry), YOLO-style tile PNG + label files,
APAD corrected coal/biomass + archive CSVs, CPCB long table, and (if rasterio is installed) a WorldPop-like
GeoTIFF. Kiln classes are drawn with different shapes so a classifier has something to learn.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "src"))
from geomkin.kilnlabels import CLASSES, PIXEL_DEG, pixel_to_latlon  # noqa: E402

rng = np.random.default_rng(0)
D = root / "data"
for sub in ("interim", "processed", "raw/apad/github/corrected", "raw/apad/github/Archive", "raw/worldpop"):
    (D / sub).mkdir(parents=True, exist_ok=True)

# kilns in 4 regional clusters
centres = [(26.8, 80.9), (25.6, 85.1), (30.7, 76.7), (23.0, 88.3)]
n = 480
reg = rng.integers(0, 4, n)
lat = np.array([centres[r][0] for r in reg]) + rng.normal(0, 0.25, n)
lon = np.array([centres[r][1] for r in reg]) + rng.normal(0, 0.25, n)
cls = rng.choice(CLASSES, n, p=[0.06, 0.52, 0.42])
tiles, boxes, bid = [], [], 0
yolo = D / "processed" / "sentinelkilndb_yolo"
for k in range(n):
    for rep in range(rng.integers(1, 3)):
        px, py = rng.uniform(16, 112, 2)
        tlat = round(lat[k] - (64 - py) * PIXEL_DEG, 4)
        tlon = round(lon[k] - (px - 64) * PIXEL_DEG, 4)
        name = f"{tlat}_{tlon}.png"
        split = rng.choice(["train", "val", "test"], p=[0.63, 0.21, 0.16])
        img = Image.new("RGB", (128, 128), tuple(int(v) for v in rng.integers(90, 140, 3)))
        dr = ImageDraw.Draw(img)
        c = cls[k]
        if c == "Zigzag":
            dr.rectangle([px - 7, py - 4, px + 7, py + 4], outline=(60, 40, 30), width=2)
        elif c == "FCBK":
            dr.ellipse([px - 7, py - 4, px + 7, py + 4], outline=(70, 50, 40), width=2)
        else:
            dr.ellipse([px - 6, py - 6, px + 6, py + 6], outline=(50, 30, 30), width=3)
        for d_ in ("images", "labels"):
            (yolo / split / d_).mkdir(parents=True, exist_ok=True)
        img.save(yolo / split / "images" / name)
        pts = [(px - 7, py - 4), (px + 7, py - 4), (px + 7, py + 4), (px - 7, py + 4)]
        (yolo / split / "labels" / name.replace(".png", ".txt")).write_text(
            f"{CLASSES.index(c)} " + " ".join(f"{v / 128:.6f}" for p in pts for v in p) + "\n")
        la, lo = pixel_to_latlon(px, py, tlat, tlon)
        tiles.append([name, split, tlat, tlon, 1, *[int(c == x) for x in CLASSES]])
        boxes.append([bid, name, split, c, px, py, la, lo, tlat, tlon, "degree_fit"])
        bid += 1
for j in range(60):  # negatives
    tlat, tlon = round(24 + rng.random() * 6, 4), round(77 + rng.random() * 10, 4)
    name = f"{tlat}_{tlon}.png"
    split = rng.choice(["train", "val", "test"])
    for d_ in ("images", "labels"):
        (yolo / split / d_).mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (128, 128), (110, 120, 100)).save(yolo / split / "images" / name)
    (yolo / split / "labels" / name.replace(".png", ".txt")).write_text("")
    tiles.append([name, split, tlat, tlon, 0, 0, 0, 0])
pd.DataFrame(tiles, columns=["image_name", "split", "tile_lat", "tile_lon", "n_boxes",
                             *[f"n_{c}" for c in CLASSES]]).to_csv(D / "interim" / "skdb_tiles.csv", index=False)
pd.DataFrame(boxes, columns=["box_id", "image_name", "split", "class", "px", "py", "lat_approx", "lon_approx",
                             "tile_lat", "tile_lon", "geo_model"]).to_csv(D / "interim" / "skdb_kilns.csv", index=False)

# APAD: 75% of kilns with 12 m jitter (CFCBK reported as FCBK), 10% swapped FCBK->ZZ, + 40 extra
sel = rng.random(n) < 0.75
apad_type = np.where(cls == "Zigzag", "ZZ", "FCBK")
conv = sel & (cls == "FCBK") & (rng.random(n) < 0.1)
apad_type[conv] = "ZZ"
a = pd.DataFrame({"id": np.arange(sel.sum()) + 1000,
                  "lat": lat[sel] + rng.normal(0, 12 / 111320, sel.sum()),
                  "lon": lon[sel] + rng.normal(0, 12 / 111320, sel.sum()), "type": apad_type[sel]})
extra = pd.DataFrame({"id": np.arange(40) + 5000, "lat": 26 + rng.random(40), "lon": 80 + rng.random(40),
                      "type": rng.choice(["FCBK", "ZZ"], 40)})
a = pd.concat([a, extra], ignore_index=True)
a["fuel"], a["state"], a["country"], a["status"], a["capacity_tonnes"] = "coal", "Uttar Pradesh", "India", "operating", 1000
pm = {"FCBK": 3.03, "ZZ": 2.27}
for fuel, f in (("coal", 1.0), ("biomass", 1.1)):
    b = a.copy()
    b["fuel"] = fuel
    b["pm25_t_yr"] = b["type"].map(pm) * f
    b["pm10_t_yr"] = b.pm25_t_yr * 1.85
    b["so2_t_yr"] = b.pm25_t_yr * 7.9
    b["Nox_t_yr"] = b.pm25_t_yr * 1.78
    b.to_csv(D / f"raw/apad/github/corrected/Brick_Kilns_IND_{fuel}.csv", index=False)
arch = a[["id", "lat", "lon", "type", "state"]].copy()
arch["schools1km"], arch["hosp1km"], arch["pop1km"] = rng.integers(0, 5, len(a)), rng.integers(0, 2, len(a)), rng.integers(500, 20000, len(a))
arch.to_csv(D / "raw/apad/github/Archive/Brick_Kilns_IGP_IND-Main.csv", index=False)

# CPCB long table
st = pd.DataFrame({"station": [f"S{i}" for i in range(12)], "state": "X", "city": "Y",
                   "latitude": 22 + rng.random(12) * 9, "longitude": 76 + rng.random(12) * 13})
rows = []
for s in st.itertuples():
    for pol, v in (("PM2.5", rng.uniform(40, 250)), ("PM10", rng.uniform(80, 400))):
        rows.append([s.station, s.state, s.city, s.latitude, s.longitude, pol, "20-11-2026 10:00:00", v])
pd.DataFrame(rows, columns=["station", "state", "city", "latitude", "longitude", "pollutant_id", "last_update",
                            "avg_value"]).to_csv(D / "interim" / "cpcb_long.csv", index=False)

try:
    import rasterio
    from rasterio.transform import from_origin

    res = 1 / 1200
    W, H = int(16 / res), int(12 / res)
    tr = from_origin(74, 33, res, res)
    pop = np.full((H, W), -99999, np.float32)
    rr, cc = np.mgrid[0:H, 0:W]
    for (cl, cn) in centres:
        r0, c0 = int((33 - cl) / res), int((cn - 74) / res)
        m = (rr - r0) ** 2 + (cc - c0) ** 2 < 300 ** 2
        pop[m] = rng.gamma(2, 20, m.sum())
    with rasterio.open(D / "raw/worldpop/ind_pop_synth.tif", "w", driver="GTiff", width=W, height=H, count=1,
                       dtype="float32", crs="EPSG:4326", transform=tr, nodata=-99999, compress="deflate") as ds:
        ds.write(pop, 1)
except ImportError:
    pass
print(f"synthetic project written under {root}: {n} kilns, {bid} boxes, {len(tiles)} tiles, APAD {len(a)}")
