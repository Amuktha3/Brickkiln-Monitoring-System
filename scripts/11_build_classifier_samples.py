"""Build classifier inputs for every SentinelKilnDB unique kiln: image chip, Sentinel-2 time series, kiln graph.

Visual  : a --chip x --chip px crop centred on the kiln, taken from the tile where the kiln is most central
Temporal: Sentinel-2 L2A patches from 05_fetch_sentinel2_timeseries.py (B04,B03,B02,B08), centre-cropped to
          --tcrop px, the latest --tmax clear observations kept; kilns without a series get mask = all False
Spatial : kNN graph (k=--k, <= --max-km) over all unique kilns; node features are added later (CNN embeddings)

Run 05 with --kilns data/interim/skdb_kilns_unique.csv so the time-series ids match these kiln ids.

Output: data/processed/classifier/{chips.npz, temporal.npz, graph.npz, meta.csv}
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, get_logger  # noqa: E402
from geomkin.geo import knn_edges  # noqa: E402
from geomkin.kilnlabels import CLASSES, TILE_PX  # noqa: E402

log = get_logger("11_samples")
OUT = PROCESSED / "classifier"
YOLO_DIR = PROCESSED / "sentinelkilndb_yolo"
S2_DIR = INTERIM / "s2_timeseries"


def safe(kid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(kid))


def crop(arr: np.ndarray, cx: float, cy: float, size: int) -> np.ndarray:
    """Crop HxWxC around (cx, cy) with edge padding."""
    h = size // 2
    pad = np.pad(arr, ((size, size), (size, size), (0, 0)), mode="edge")
    x0, y0 = int(round(cx)) - h + size, int(round(cy)) - h + size
    return pad[y0:y0 + size, x0:x0 + size]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chip", type=int, default=32)
    ap.add_argument("--tcrop", type=int, default=24)
    ap.add_argument("--tmax", type=int, default=24)
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--max-km", type=float, default=3.0)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    boxes = pd.read_csv(INTERIM / "skdb_boxes_with_kiln.csv")
    kilns = pd.read_csv(INTERIM / "skdb_kilns_unique.csv")
    split = pd.read_csv(INTERIM / "kiln_split.csv")
    tsplit = pd.read_csv(INTERIM / "tile_split.csv")[["image_name", "block"]]
    kilns = kilns.merge(split, on="kiln_id", how="left")
    kilns["split_spatial"] = kilns.split_spatial.fillna("excluded")
    # block id per kiln (for spatially grouped cross-fitting folds)
    kb = boxes[["kiln_id", "image_name"]].merge(tsplit, on="image_name").groupby("kiln_id").block.first()
    kilns["block"] = kilns.kiln_id.map(kb).fillna("none")

    # most central box per kiln
    boxes["edge"] = np.minimum.reduce([boxes.px, boxes.py, TILE_PX - boxes.px, TILE_PX - boxes.py])
    best = boxes.sort_values("edge", ascending=False).drop_duplicates("kiln_id").set_index("kiln_id")
    kilns = kilns[kilns.kiln_id.isin(best.index)].reset_index(drop=True)

    chips = np.zeros((len(kilns), args.chip, args.chip, 3), np.uint8)
    cache: dict[str, np.ndarray] = {}
    for i, kid in enumerate(kilns.kiln_id):
        b = best.loc[kid]
        p = YOLO_DIR / b.split / "images" / f"{Path(b.image_name).stem}.png"
        if p not in cache:
            if len(cache) > 2000:
                cache.clear()
            cache[p] = np.asarray(Image.open(p).convert("RGB"))
        chips[i] = crop(cache[p], b.px, b.py, args.chip)
        if (i + 1) % 10000 == 0:
            log.info("  chips %d/%d", i + 1, len(kilns))
    y = kilns["class"].map({c: i for i, c in enumerate(CLASSES)}).to_numpy()
    np.savez_compressed(OUT / "chips.npz", x=chips, y=y, kiln_id=kilns.kiln_id.to_numpy().astype(str),
                        split=kilns.split_spatial.to_numpy().astype(str), block=kilns.block.to_numpy().astype(str),
                        lat=kilns.lat.to_numpy(), lon=kilns.lon.to_numpy())
    log.info("chips: %s, classes %s, splits %s", chips.shape, np.bincount(y, minlength=3),
             kilns.split_spatial.value_counts().to_dict())

    # temporal
    T, C, S = args.tmax, 4, args.tcrop
    idx, X, M, MON, DAYS = [], [], [], [], []
    for i, kid in enumerate(kilns.kiln_id):
        f = S2_DIR / f"{safe(kid)}.npz"
        if not f.exists():
            continue
        z = np.load(f)
        x, dates = z["x"], pd.to_datetime(z["dates"].astype(str))
        if len(x) == 0:
            continue
        x, dates = x[-T:], dates[-T:]
        h0 = (x.shape[-1] - S) // 2
        x = x[:, :, h0:h0 + S, h0:h0 + S]
        n = len(x)
        xx = np.zeros((T, C, S, S), np.uint16)
        xx[:n] = x
        m = np.zeros(T, bool)
        m[:n] = True
        mon = np.zeros(T, np.int64)
        mon[:n] = dates.month
        dd = np.zeros(T, np.float32)
        dd[:n] = (dates - dates[0]).days
        idx.append(i)
        X.append(xx)
        M.append(m)
        MON.append(mon)
        DAYS.append(dd)
    if idx:
        np.savez_compressed(OUT / "temporal.npz", idx=np.array(idx), x=np.stack(X), mask=np.stack(M),
                            month=np.stack(MON), days=np.stack(DAYS))
    log.info("temporal series for %d / %d kilns (%s)", len(idx), len(kilns),
             "fetch more with 05 using --kilns data/interim/skdb_kilns_unique.csv" if len(idx) < len(kilns) else "all")

    ei, dist = knn_edges(kilns.lat, kilns.lon, args.k, args.max_km * 1000)
    np.savez_compressed(OUT / "graph.npz", edge_index=ei, dist_m=dist.astype(np.float32))
    deg = np.bincount(ei[1], minlength=len(kilns))
    log.info("graph: %d nodes, %d edges, median in-degree %d, isolated %d", len(kilns), ei.shape[1],
             int(np.median(deg)), int((deg == 0).sum()))
    kilns.to_csv(OUT / "meta.csv", index=False)


if __name__ == "__main__":
    main()
